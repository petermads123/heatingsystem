"""The whole control: readings in, commands out.

`HeatingControl.update` is called often, every few seconds, with what the house looks like and
the time since the call before. It keeps the guards up to date and returns what every source
and pump should do. With ``step=True``, once every `Settings.step`, it also takes a step of
the control: the PI controllers and a new plan for the hours ahead.

It holds no clock, reads no sensor and sends nothing. That is the caller's job.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from heatingsystem._validation import between, clamp
from heatingsystem.guards import (
    Blocking,
    CircuitPump,
    Relief,
    ReliefPhase,
    SleepLock,
)
from heatingsystem.house import (
    Circuit,
    HeatingType,
    House,
    Role,
    Room,
    Source,
    SourceKind,
    find_problems,
)
from heatingsystem.lookback import LookBack
from heatingsystem.pi import PIController
from heatingsystem.planning import (
    Group,
    PlannedRoom,
    PlannedSource,
    heat_from,
    make_plan,
)
from heatingsystem.price import heat_costs

SNAPSHOT_VERSION = 2
READABLE_VERSIONS = (1, 2)
"""The snapshots `HeatingControl.restore` takes. Version 1 had no plan in it."""

LEAST_SLOT = 900.0
"""The shortest slot of the plan in seconds. A longer step gives a longer slot."""

SLEEP_CORRECTION_HOURS = 1.0
"""The least time between two corrections of a sleeping room's valves."""


class Mode(StrEnum):
    """Who decides over a source."""

    AUTO = "auto"
    FIXED = "fixed"
    CLOSED = "closed"


class Reason(StrEnum):
    """Why a source does what it does, or what holds for a room."""

    AUTO = "auto"
    FIXED = "fixed"
    CLOSED = "closed"
    NOT_INCLUDED = "not_included"
    ASLEEP = "asleep"
    NO_MEASUREMENT = "no_measurement"
    BLOCKED = "blocked"
    RELIEF = "relief"
    FAULT = "fault"


@dataclass(frozen=True, slots=True)
class RoomReading:
    """What a room looks like.

    Attributes:
        temperature: The temperature in °C, or None when no sensor answers.
        setpoint: The setpoint in °C, or None when it is not known for the moment.
        included: Whether the control runs the room. When it does not, the room's valves and
            thermostats regulate themselves.
        asleep: Whether somebody sleeps in the room.
        max_asleep: The most its valves may be open while somebody sleeps.
    """

    temperature: float | None = None
    setpoint: float | None = None
    included: bool = True
    asleep: bool = False
    max_asleep: float = 1.0


@dataclass(frozen=True, slots=True)
class SourceReading:
    """What a source looks like.

    Attributes:
        mode: Who decides over it.
        fixed: Its opening in the mode fixed. An on/off source is then always on.
        on: Whether an on/off source is on, or None when it cannot be reached.
        position: How far a modulating source is open, or None when that is not known.
    """

    mode: Mode = Mode.AUTO
    fixed: float = 1.0
    on: bool | None = None
    position: float | None = None


@dataclass(frozen=True, slots=True)
class ProducerReading:
    """What the producer looks like.

    Attributes:
        online: Whether it can be reached.
        heating: Whether it makes heat for the rooms right now, or None when not known.
        pump_on: Whether its pump for the rooms runs, or None when not known.
    """

    online: bool = True
    heating: bool | None = None
    pump_on: bool | None = None


@dataclass(frozen=True, slots=True)
class Reading:
    """What the house looks like now. What is left out counts as not known.

    Attributes:
        rooms: The rooms, by id.
        sources: The sources, by id.
        pumps: Whether each circuit's own pump runs, by circuit id.
        producer: The producer, or None for a house without one, which has no blocking, no
            pressure to keep relays open and no relief.
        prices: The price of power in each slot, the current one first.
        slot_hours: The length of a price slot in hours.
    """

    rooms: Mapping[str, RoomReading] = field(default_factory=dict)
    sources: Mapping[str, SourceReading] = field(default_factory=dict)
    pumps: Mapping[str, bool | None] = field(default_factory=dict)
    producer: ProducerReading | None = None
    prices: Sequence[float] = ()
    slot_hours: float = 0.25


@dataclass(frozen=True, slots=True)
class RoomResult:
    """What the control thinks about a room.

    Attributes:
        reason: What holds for the room.
        p_term: The proportional term, or None when the room is not regulated.
        i_term: The integral term.
        wish: The wish from the PI controller, or None when the room is not regulated.
        delivered: The heat the room has had in the hours its type looks back, or None when
            nothing is remembered.
        planned: The heat it gets in the hours ahead, or None when it is not regulated.
        reached: The heat of all those hours together, which the plan holds against the wish,
            or None when the room is not regulated.
        hours_back: How many hours `delivered` holds. Fewer than its type looks back until
            that much is remembered.
        hours_ahead: How many hours `planned` holds.
    """

    reason: Reason
    p_term: float | None
    i_term: float
    wish: float | None
    delivered: float | None
    planned: float | None
    reached: float | None
    hours_back: float
    hours_ahead: float


@dataclass(frozen=True, slots=True)
class SourceResult:
    """What a source should do.

    Attributes:
        value: The command: 0 or 1 for an on/off source, the opening from 0 to 1 for a
            modulating one, the setpoint in °C for a thermostat. None means that the source
            regulates itself.
        reason: What decided the command.
        share: How far open it has been in the hours its type looks back, or None when
            nothing is remembered.
        plan: Its opening in each slot ahead, the current one first. Empty when it is not
            planned.
    """

    value: float | None
    reason: Reason
    share: float | None = None
    plan: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class Result:
    """What the whole house should do.

    Attributes:
        rooms: The rooms, by id.
        sources: The sources, by id.
        pumps: Whether each circuit's own pump should run, by circuit id; None while that is
            not known.
        blocked: Whether the hydronic sources are blocked by a still producer pump.
        relief: Where the relief is.
        slot_hours: The length of a slot in the plans, in hours.
        failures: How many plans in a row have failed.
        error: Why the latest one failed, empty when it did not.
    """

    rooms: Mapping[str, RoomResult]
    sources: Mapping[str, SourceResult]
    pumps: Mapping[str, bool | None]
    blocked: bool
    relief: ReliefPhase
    slot_hours: float
    failures: int
    error: str


class _RoomState:
    """What is remembered about a room."""

    def __init__(self, room: Room) -> None:
        self.pi = PIController(room.kp, room.ki)
        self.lock = SleepLock()
        self.missing = 0
        self.seconds = 0.0
        self.setpoint: float | None = None
        self.wish: float | None = None
        self.planned: float | None = None
        self.reached: float | None = None

    def forget_step(self) -> None:
        """Drop the results of the latest step, for a room that is not regulated."""
        self.wish = self.planned = self.reached = self.pi.p_term = None

    def to_dict(self) -> dict[str, Any]:
        """Return the state as JSON-ready data."""
        return {
            "pi": self.pi.to_dict(),
            "lock": self.lock.to_dict(),
            "missing": self.missing,
            "seconds": self.seconds,
            "setpoint": self.setpoint,
            "wish": self.wish,
            "planned": self.planned,
            "reached": self.reached,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored state."""
        self.pi.restore(data["pi"])
        self.lock.restore(data["lock"])
        self.missing = int(data["missing"])
        self.seconds = float(data["seconds"])
        self.setpoint = data["setpoint"]
        self.wish = data["wish"]
        self.planned = data.get("planned")
        self.reached = data.get("reached")


class _SourceState:
    """What is remembered about a source."""

    def __init__(self, hours_back: float) -> None:
        self.look = LookBack(hours_back)
        self.opening = 0.0
        self.plan: tuple[float, ...] = ()
        self.seconds = 0.0
        self.open_seconds = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return the state as JSON-ready data."""
        return {
            "look": self.look.to_dict(),
            "opening": self.opening,
            "plan": list(self.plan),
            "seconds": self.seconds,
            "open_seconds": self.open_seconds,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored state."""
        self.look.restore(data["look"])
        self.opening = float(data["opening"])
        self.plan = tuple(float(opening) for opening in data.get("plan", ()))
        self.seconds = float(data["seconds"])
        self.open_seconds = float(data.get("open_seconds", 0.0))


class HeatingControl:
    """Runs a house: one PI controller per room, one plan for all of them."""

    def __init__(self, house: House) -> None:
        """Create a control with nothing remembered.

        Args:
            house: The house to run.

        Raises:
            ValueError: If the house has problems.
        """
        self._rooms: dict[str, _RoomState] = {}
        self._sources: dict[str, _SourceState] = {}
        self._pumps: dict[str, CircuitPump] = {}
        self._blocking = Blocking()
        self._relief = Relief()
        self._failures = 0
        self._error = ""
        self.set_house(house)

    @property
    def house(self) -> House:
        """The house that is run."""
        return self._house

    def set_house(self, house: House) -> None:
        """Take over a changed house. What is not changed keeps everything it remembers.

        Args:
            house: The new house.

        Raises:
            ValueError: If the house has problems. The house before is then kept.
        """
        problems = find_problems(house)
        if problems:
            listed = ", ".join(f"{p.where} {p.id} {p.code} {p.field}" for p in problems)
            raise ValueError(f"the house has {len(problems)} problems: {listed}")
        self._house = house
        self._circuits = {circuit.id: circuit for circuit in house.circuits}
        self._kinds = {source.id: source.kind for source in house.sources}
        self._rooms = {
            room.id: self._rooms.get(room.id, _RoomState(room)) for room in house.rooms
        }
        for room in house.rooms:
            self._rooms[room.id].pi.kp = room.kp
            self._rooms[room.id].pi.ki = room.ki
        back = {
            source.id: house.types[self._heating_type(source)].hours_back
            for source in house.sources
        }
        self._sources = {
            id_: self._sources.get(id_, _SourceState(hours))
            for id_, hours in back.items()
        }
        for id_, hours in back.items():
            self._sources[id_].look.resize(hours)
        self._pumps = {
            circuit.id: self._pumps.get(circuit.id, CircuitPump())
            for circuit in house.circuits
            if circuit.has_pump
        }

    def reset_room(self, room: str) -> None:
        """Start a room's integral term over from 0.

        Args:
            room: The id of the room.

        Raises:
            KeyError: If the house has no such room.
        """
        self._rooms[room].pi.reset()

    def update(self, reading: Reading, seconds: float, step: bool = False) -> Result:
        """Bring the control up to date.

        Args:
            reading: What the house looks like now.
            seconds: The time since the update before.
            step: Whether to take a step of the control as well.

        Returns:
            What the house should do.

        Raises:
            ValueError: If ``seconds`` is negative or not finite.
        """
        between("seconds", seconds, 0.0)
        settings = self._house.settings
        producer = reading.producer
        blocked = self._blocking.update(
            producer.pump_on if producer else None,
            producer is not None and producer.online,
            seconds,
            settings.block_after,
            settings.release_after,
        )
        self._count_time(reading, seconds, blocked)
        self._watch_sleep(reading)
        if step:
            self._step(reading)
        relief = self._relief.update(
            self._relief_needed(reading),
            self._relief_valves(reading, blocked),
            seconds,
            settings.relief_delay,
            settings.relief_max,
            settings.relief_step,
            settings.relief_rearm,
        )
        pumps = {
            id_: pump.update(
                [
                    reading.sources.get(source.id, SourceReading()).on
                    for source in self._relays(id_)
                ],
                reading.pumps.get(id_),
                seconds,
                self._circuits[id_].pump_start_delay,
                self._circuits[id_].pump_run_on,
            )
            for id_, pump in self._pumps.items()
        }
        return Result(
            rooms={
                room.id: self._room_result(room, reading, blocked)
                for room in self._house.rooms
            },
            sources={
                source.id: self._source_result(source, reading, blocked, relief)
                for source in self._house.sources
            },
            pumps=pumps,
            blocked=blocked,
            relief=self._relief.phase,
            slot_hours=self._slot_hours,
            failures=self._failures,
            error=self._error,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return everything that is remembered as JSON-ready data. The house is not in it.

        Returns:
            The data `restore` takes.
        """
        return {
            "version": SNAPSHOT_VERSION,
            "rooms": {id_: state.to_dict() for id_, state in self._rooms.items()},
            "sources": {id_: state.to_dict() for id_, state in self._sources.items()},
            "pumps": {id_: pump.to_dict() for id_, pump in self._pumps.items()},
            "blocking": self._blocking.to_dict(),
            "relief": self._relief.to_dict(),
        }

    def restore(self, data: Mapping[str, Any]) -> None:
        """Take over what was remembered. What the house no longer has is left out.

        Args:
            data: What `to_dict` returned.

        Raises:
            ValueError: If the data is from another version or a value in it is not valid.
                What is remembered may then be mixed; start over with a new control.
            KeyError: If something is missing in the data.
        """
        if data.get("version") not in READABLE_VERSIONS:
            raise ValueError(
                f"the snapshot must be version {READABLE_VERSIONS}, "
                f"got {data.get('version')!r}"
            )
        for id_, room in self._rooms.items():
            if id_ in data["rooms"]:
                room.restore(data["rooms"][id_])
        for id_, source in self._sources.items():
            if id_ in data["sources"]:
                source.restore(data["sources"][id_])
        for id_, pump in self._pumps.items():
            if id_ in data["pumps"]:
                pump.restore(data["pumps"][id_])
        self._blocking.restore(data["blocking"])
        self._relief.restore(data["relief"])

    # --- looking things up

    @property
    def _slot_hours(self) -> float:
        """The length of a slot in the plan, in hours."""
        return max(self._house.settings.step, LEAST_SLOT) / 3600

    def _heating_type(self, source: Source) -> HeatingType:
        """Return the heating type of a source's circuit."""
        return self._circuits[source.circuit].heating_type

    def _relays(self, circuit: str) -> list[Source]:
        """Return the on/off sources of a circuit."""
        return [
            source
            for source in self._house.sources
            if source.circuit == circuit and source.kind is SourceKind.ON_OFF
        ]

    def _takers(self) -> list[Circuit]:
        """Return the circuits that are meant to take the producer's heat."""
        return [c for c in self._house.circuits if c.role is Role.TAKER]

    def _coverage(self, room: Room) -> dict[str, float]:
        """Return the room's coverage by the sources whose opening is calculated."""
        return {
            id_: share
            for id_, share in room.coverage.items()
            if self._kinds[id_] is not SourceKind.THERMOSTAT
        }

    def _rooms_of(self, source: str) -> list[Room]:
        """Return the rooms a source covers."""
        return [room for room in self._house.rooms if source in room.coverage]

    def _unmeasured(self, room: Room) -> bool:
        """Return whether a room has been without a temperature for too long."""
        return self._rooms[room.id].missing >= self._house.settings.missing_after

    def _locked(self, source: str, reading: Reading) -> float | None:
        """Return the opening a source is locked on by sleep, or None."""
        if self._kinds[source] is not SourceKind.MODULATING:
            return None
        openings = []
        for room in self._rooms_of(source):
            opening = self._rooms[room.id].lock.opening
            if opening is not None:
                most = reading.rooms.get(room.id, RoomReading()).max_asleep
                openings.append(min(opening, clamp(most)))
        return max(openings) if openings else None

    # --- between the steps

    def _count_time(self, reading: Reading, seconds: float, blocked: bool) -> None:
        """Count the time for everything that is not paused by the blocking."""
        for room in self._house.rooms:
            if not (blocked and room.heating_type.hydronic):
                self._rooms[room.id].seconds += seconds
        for source in self._house.sources:
            if blocked and self._heating_type(source).hydronic:
                continue
            now = reading.sources.get(source.id, SourceReading())
            opened = float(bool(now.on))
            if source.kind is SourceKind.MODULATING:
                if now.position is None:
                    continue
                opened = clamp(now.position)
            state = self._sources[source.id]
            state.seconds += seconds
            state.open_seconds += opened * seconds

    def _watch_sleep(self, reading: Reading) -> None:
        """Lock the valves when somebody falls asleep, and let go when all are up."""
        for room in self._house.rooms:
            state = self._rooms[room.id]
            now = reading.rooms.get(room.id, RoomReading())
            valves = any(
                self._kinds[id_] is SourceKind.MODULATING for id_ in room.coverage
            )
            if not (now.asleep and now.included and valves):
                state.lock.release()
            elif not state.lock.locked:
                setpoint = now.setpoint if now.setpoint is not None else state.setpoint
                state.lock.lock(state.pi.i_term, setpoint)

    def _relief_needed(self, reading: Reading) -> bool | None:
        """Return whether the producer makes heat that too few relays take."""
        settings = self._house.settings
        producer = reading.producer
        takers = self._takers()
        if producer is None or not producer.online or not settings.relief_enabled:
            return False
        if not takers or producer.heating is False:
            return False
        counts = [self._open_relays(circuit, reading) for circuit in takers]
        fewest = min(counts) if settings.min_open_per_circuit else sum(counts)
        if fewest >= settings.min_open:
            return False
        return producer.heating

    def _open_relays(self, circuit: Circuit, reading: Reading) -> int:
        """Return how many relays of a circuit take heat: on, with the pump running."""
        if circuit.has_pump and not reading.pumps.get(circuit.id):
            return 0
        return sum(
            bool(reading.sources.get(source.id, SourceReading()).on)
            for source in self._relays(circuit.id)
        )

    def _relief_valves(self, reading: Reading, blocked: bool) -> dict[str, float]:
        """Return the valves a relief may open, with the opening each has without it."""
        valves = {}
        for source in self._house.sources:
            if (
                source.kind is SourceKind.MODULATING
                and self._circuits[source.circuit].role is Role.RELIEF
            ):
                value, reason = self._valve(source, reading, blocked)
                if reason in (Reason.AUTO, Reason.FAULT) and value is not None:
                    valves[source.id] = value
        return valves

    # --- the step

    def _step(self, reading: Reading) -> None:
        """Take a step: the rooms, and then a new plan."""
        for source in self._house.sources:
            state = self._sources[source.id]
            if source.kind is not SourceKind.THERMOSTAT:
                state.look.record(state.seconds / 3600, state.open_seconds / 3600)
            state.seconds = state.open_seconds = 0.0
        for room in self._house.rooms:
            self._step_room(room, reading)
        try:
            self._plan(reading)
        except (ArithmeticError, ValueError) as error:
            self._failures += 1
            self._error = str(error)
        else:
            self._failures = 0
            self._error = ""

    def _step_room(self, room: Room, reading: Reading) -> None:
        """Take a step for one room: its PI controller."""
        state = self._rooms[room.id]
        now = reading.rooms.get(room.id, RoomReading())
        settings = self._house.settings
        hours, state.seconds = state.seconds / 3600, 0.0
        if now.setpoint is not None:
            state.setpoint = now.setpoint
        if not now.included:
            state.missing = 0
            state.forget_step()
            return
        if now.temperature is None or state.setpoint is None:
            state.missing += 1
            if self._unmeasured(room):
                state.forget_step()
            return
        state.missing = 0
        if not self._coverage(room):
            state.forget_step()
            return
        if state.lock.locked:
            setpoint = state.lock.setpoint
            error = (state.setpoint if setpoint is None else setpoint) - now.temperature
            due = state.lock.may_correct(
                error, room.safety_band, hours, SLEEP_CORRECTION_HOURS
            )
            state.wish = state.pi.update(error, hours if due else 0.0)
            if due:
                state.lock.correct(state.wish)
            return
        held = (
            state.wish is not None
            and state.reached is not None
            and abs(state.reached - state.wish) > settings.hold_threshold
        )
        error = state.setpoint - now.temperature
        state.wish = state.pi.update(error, hours, settings.hold_rate if held else 1.0)

    def _regulated(self) -> list[tuple[Room, float]]:
        """Return the rooms that want something, with their wish."""
        regulated = []
        for room in self._house.rooms:
            wish = self._rooms[room.id].wish
            if wish is not None:
                regulated.append((room, wish))
        return regulated

    def _known_openings(self, reading: Reading) -> dict[str, float]:
        """Return the openings the plan cannot change."""
        wanted = {id_ for room, _ in self._regulated() for id_ in room.coverage}
        known: dict[str, float] = {}
        for source in self._house.sources:
            if source.kind is SourceKind.THERMOSTAT:
                continue
            now = reading.sources.get(source.id, SourceReading())
            relay = source.kind is SourceKind.ON_OFF
            locked = self._locked(source.id, reading)
            unmeasured = any(
                self._unmeasured(room) for room in self._rooms_of(source.id)
            )
            if now.mode is Mode.FIXED:
                known[source.id] = 1.0 if relay else clamp(now.fixed)
            elif now.mode is Mode.CLOSED:
                known[source.id] = 0.0
            elif locked is not None:
                known[source.id] = locked
            elif unmeasured and not relay:
                known[source.id] = self._sources[source.id].opening
            elif unmeasured or source.id not in wanted:
                known[source.id] = 0.0
        return known

    def _limits(self, reading: Reading) -> tuple[list[Group], list[Group]]:
        """Return the groups that should be open enough, and not too open."""
        settings = self._house.settings
        boxes = {
            circuit.id: tuple(source.id for source in self._relays(circuit.id))
            for circuit in self._house.circuits
        }
        takers = [boxes[circuit.id] for circuit in self._takers()]
        if not settings.min_open_per_circuit:
            takers = [tuple(id_ for box in takers for id_ in box)]
        at_least = [
            Group(box, settings.min_open, settings.min_open_weight)
            for box in takers
            if box and reading.producer is not None
        ]
        at_most = [
            Group(boxes[circuit.id], circuit.max_open, settings.max_open_weight)
            for circuit in self._house.circuits
            if circuit.max_open is not None
        ]
        return at_least, at_most

    def _slots(self, room: Room) -> int:
        """Return how many slots ahead the room's sources are planned."""
        plans = [len(self._sources[id_].plan) for id_ in self._coverage(room)]
        return max(plans, default=0)

    def _balance(self, room: Room, wish: float) -> tuple[float, float]:
        """Return the hours looked back, and the full heat in them above the wish."""
        coverage = self._coverage(room)
        total = sum(coverage.values())
        covered = balance = 0.0
        for id_, share in coverage.items():
            look = self._sources[id_].look
            if look.share is not None:
                covered += share / total * look.covered
                balance += share / total * look.covered * (look.share - wish)
        return covered, balance

    def _plan(self, reading: Reading) -> None:
        """Plan the hours ahead and take over what it says for now."""
        settings = self._house.settings
        slot_hours = self._slot_hours
        regulated = self._regulated()
        rooms = []
        for room, wish in regulated:
            type_ = self._house.types[room.heating_type]
            costs = heat_costs(
                reading.prices,
                reading.slot_hours,
                type_.price_weights,
                max(1, round(type_.hours_ahead / slot_hours)),
                slot_hours,
            )
            rooms.append(
                PlannedRoom(
                    wish,
                    self._coverage(room),
                    costs,
                    self._balance(room, wish)[1],
                    room.priority,
                    room.evenness,
                )
            )
        known = self._known_openings(reading)
        at_least, at_most = self._limits(reading)
        sources = {}
        for source in self._house.sources:
            if source.kind is not SourceKind.THERMOSTAT:
                state = self._sources[source.id]
                sources[source.id] = PlannedSource(
                    on_off=source.kind is SourceKind.ON_OFF,
                    before=state.opening,
                    hours=state.look.covered * (state.look.share or 0.0),
                    fixed=known.get(source.id),
                )
        plan = make_plan(
            rooms,
            sources,
            slot_hours,
            at_least,
            at_most,
            settings.price_weight,
            settings.switch_weight,
        )
        for id_, openings in plan.items():
            self._take_over(id_, openings, known.get(id_))
        for room, wish in regulated:
            self._sum_up(room, wish, slot_hours)

    def _take_over(
        self, source: str, openings: tuple[float, ...], known: float | None
    ) -> None:
        """Take over a source's plan. A valve waits until it moves its deadband."""
        state = self._sources[source]
        state.plan = openings
        now = known if known is not None else openings[0]
        if known is None and self._kinds[source] is SourceKind.MODULATING:
            now = round(now, 2)
            deadband = max(room.deadband for room in self._rooms_of(source))
            if abs(now - state.opening) < deadband - 1e-9:
                now = state.opening
        state.opening = now

    def _sum_up(self, room: Room, wish: float, slot_hours: float) -> None:
        """Work out what a room gets from the plan, and together with what it has had."""
        coverage = self._coverage(room)
        plans = {id_: self._sources[id_].plan for id_ in coverage}
        slots = self._slots(room)
        ahead = slots * slot_hours
        state = self._rooms[room.id]
        state.planned = heat_from(
            coverage, {id_: sum(plan) / slots for id_, plan in plans.items()}
        )
        covered, balance = self._balance(room, wish)
        surplus = balance + (state.planned - wish) * ahead
        state.reached = clamp(wish + surplus / (covered + ahead))

    # --- the results

    def _valve(
        self, source: Source, reading: Reading, blocked: bool
    ) -> tuple[float | None, Reason]:
        """Return what a valve does when there is no relief. The first that holds wins."""
        now = reading.sources.get(source.id, SourceReading())
        rooms = self._rooms_of(source.id)
        locked = self._locked(source.id, reading)
        answer: tuple[float | None, Reason]
        if not self._included(rooms, reading):
            answer = None, Reason.NOT_INCLUDED
        elif now.mode is Mode.FIXED:
            answer = clamp(now.fixed), Reason.FIXED
        elif now.mode is Mode.CLOSED:
            answer = 0.0, Reason.CLOSED
        elif locked is not None:
            answer = locked, Reason.ASLEEP
        elif any(self._unmeasured(room) for room in rooms):
            answer = None, Reason.NO_MEASUREMENT
        elif blocked and self._heating_type(source).hydronic:
            answer = 0.0, Reason.BLOCKED
        elif self._failures >= self._house.settings.failures_allowed:
            answer = 0.0, Reason.FAULT
        else:
            answer = self._sources[source.id].opening, Reason.AUTO
        value, reason = answer
        return (None if value is None else round(value, 2)), reason

    def _relay(
        self, source: Source, reading: Reading, blocked: bool
    ) -> tuple[float | None, Reason]:
        """Return what a relay does. The first that holds wins."""
        now = reading.sources.get(source.id, SourceReading())
        if now.mode is Mode.FIXED:
            return 1.0, Reason.FIXED
        if now.mode is Mode.CLOSED:
            return 0.0, Reason.CLOSED
        if blocked and self._heating_type(source).hydronic:
            return 0.0, Reason.BLOCKED
        if any(self._unmeasured(room) for room in self._rooms_of(source.id)):
            return 0.0, Reason.NO_MEASUREMENT
        if self._failures >= self._house.settings.failures_allowed:
            return 0.0, Reason.FAULT
        if not self._included(self._rooms_of(source.id), reading):
            return 0.0, Reason.NOT_INCLUDED
        return self._sources[source.id].opening, Reason.AUTO

    def _thermostat(
        self, source: Source, reading: Reading, blocked: bool
    ) -> tuple[float | None, Reason]:
        """Return the setpoint of a thermostat. The first that holds wins."""
        rooms = self._rooms_of(source.id)
        closed = self._house.settings.closed_setpoint
        if not self._included(rooms, reading):
            return None, Reason.NOT_INCLUDED
        if reading.sources.get(source.id, SourceReading()).mode is Mode.CLOSED:
            return closed, Reason.CLOSED
        if blocked and self._heating_type(source).hydronic:
            return closed, Reason.BLOCKED
        now = reading.rooms.get(rooms[0].id, RoomReading())
        known = self._rooms[rooms[0].id].setpoint
        return (known if now.setpoint is None else now.setpoint), Reason.AUTO

    def _included(self, rooms: Sequence[Room], reading: Reading) -> bool:
        """Return whether any of the rooms is run by the control."""
        return any(reading.rooms.get(room.id, RoomReading()).included for room in rooms)

    def _source_result(
        self,
        source: Source,
        reading: Reading,
        blocked: bool,
        relief: frozenset[str],
    ) -> SourceResult:
        """Return what a source should do."""
        state = self._sources[source.id]
        if source.kind is SourceKind.THERMOSTAT:
            value, reason = self._thermostat(source, reading, blocked)
            return SourceResult(value, reason)
        if source.kind is SourceKind.ON_OFF:
            value, reason = self._relay(source, reading, blocked)
            return SourceResult(value, reason, state.look.share, state.plan)
        value, reason = self._valve(source, reading, blocked)
        if source.id in relief and reason in (Reason.AUTO, Reason.FAULT):
            value, reason = self._house.settings.relief_opening, Reason.RELIEF
        return SourceResult(value, reason, state.look.share, state.plan)

    def _room_result(self, room: Room, reading: Reading, blocked: bool) -> RoomResult:
        """Return what the control thinks about a room."""
        state = self._rooms[room.id]
        now = reading.rooms.get(room.id, RoomReading())
        if not now.included:
            reason = Reason.NOT_INCLUDED
        elif state.lock.locked:
            reason = Reason.ASLEEP
        elif self._unmeasured(room):
            reason = Reason.NO_MEASUREMENT
        elif blocked and room.heating_type.hydronic:
            reason = Reason.BLOCKED
        elif self._failures >= self._house.settings.failures_allowed:
            reason = Reason.FAULT
        else:
            reason = Reason.AUTO
        shares = {id_: self._sources[id_].look.share for id_ in self._coverage(room)}
        given = {id_: share for id_, share in shares.items() if share is not None}
        known = {id_: share for id_, share in room.coverage.items() if id_ in given}
        return RoomResult(
            reason=reason,
            p_term=state.pi.p_term,
            i_term=state.pi.i_term,
            wish=state.wish,
            delivered=heat_from(known, given) if known else None,
            planned=state.planned,
            reached=state.reached,
            hours_back=self._balance(room, 0.0)[0],
            hours_ahead=self._slots(room) * self._slot_hours,
        )


def main() -> None:
    """Showcase one step for a kitchen that is too cold."""
    house = House(
        circuits=(Circuit("box", HeatingType.FLOOR, Role.TAKER, max_open=3),),
        sources=(
            Source("relay_1", "box", SourceKind.ON_OFF),
            Source("relay_2", "box", SourceKind.ON_OFF),
        ),
        rooms=(Room("kitchen", HeatingType.FLOOR, {"relay_1": 0.5, "relay_2": 0.5}),),
    )
    reading = Reading(
        rooms={"kitchen": RoomReading(temperature=20.0, setpoint=22.0)},
        sources={
            "relay_1": SourceReading(on=False),
            "relay_2": SourceReading(on=False),
        },
        prices=[3.0] * 8 + [1.0] * 32,
    )
    control = HeatingControl(house)

    result = control.update(reading, seconds=900.0, step=True)

    print(f"the kitchen wishes {result.rooms['kitchen'].wish:.0%}")
    for id_, source in result.sources.items():
        print(f"{id_}: {''.join('#' if opening else '.' for opening in source.plan)}")


if __name__ == "__main__":
    main()
