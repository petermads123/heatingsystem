"""The house as data: heating types, circuits, sources and rooms, and their check.

Every share is a fraction from 0 to 1, every temperature is in °C. A house is plain data and
can be built with mistakes in it; `find_problems` lists them all at once, so a setup page can
show them, and `HeatingControl` refuses a house that has any.
"""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class HeatingType(StrEnum):
    """How a room is heated. A room has exactly one type."""

    FLOOR = "floor"
    RADIATOR = "radiator"
    ELECTRIC_FLOOR = "electric_floor"

    @property
    def hydronic(self) -> bool:
        """Whether the heat comes as water from the producer."""
        return self is not HeatingType.ELECTRIC_FLOOR


class SourceKind(StrEnum):
    """How a source is commanded."""

    ON_OFF = "on_off"
    MODULATING = "modulating"
    THERMOSTAT = "thermostat"


class Role(StrEnum):
    """What a circuit does for the producer.

    A taker is meant to take the heat the producer makes. A relief circuit is opened when the
    takers do not.
    """

    TAKER = "taker"
    RELIEF = "relief"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class TypeSettings:
    """The time scales and price weights of one heating type.

    Attributes:
        hours_ahead: How many hours of prices the current price is compared with.
        payback_hours: Within how many hours heat that was moved is paid back.
        window_hours: How many hours an on/off source looks back.
        price_weights: How the power used by heat started now spreads over this price slot
            and the following ones. The weights sum to 1.
    """

    hours_ahead: float = 8.0
    payback_hours: float = 8.0
    window_hours: float = 8.0
    price_weights: tuple[float, ...] = (0.5, 0.5)


def default_types() -> dict[HeatingType, TypeSettings]:
    """Return the settings each heating type starts with.

    Returns:
        One `TypeSettings` per `HeatingType`.
    """
    return {
        HeatingType.FLOOR: TypeSettings(),
        HeatingType.RADIATOR: TypeSettings(3.0, 3.0, 3.0),
        HeatingType.ELECTRIC_FLOOR: TypeSettings(4.0, 4.0, 2.0, (1.0,)),
    }


@dataclass(frozen=True, slots=True)
class Circuit:
    """Sources that belong together, such as the outputs of one relay box.

    Attributes:
        id: The circuit's name in the data.
        heating_type: What the circuit heats with.
        role: What the circuit does for the producer.
        max_open: How many of its on/off sources may be open before the allocation
            pushes back, or None for no limit.
        has_pump: Whether the circuit has a circulation pump of its own.
        pump_start_delay: Seconds from the first source opens to the pump starts, so the
            valve is open before the pump runs.
        pump_run_on: Seconds from the last source closes to the pump stops.
    """

    id: str
    heating_type: HeatingType
    role: Role = Role.NONE
    max_open: int | None = None
    has_pump: bool = False
    pump_start_delay: float = 180.0
    pump_run_on: float = 180.0


@dataclass(frozen=True, slots=True)
class Source:
    """One thing that can let heat into rooms: a relay, a valve or a thermostat.

    Attributes:
        id: The source's name in the data.
        circuit: The id of the circuit it belongs to.
        kind: How it is commanded.
    """

    id: str
    circuit: str
    kind: SourceKind


@dataclass(frozen=True, slots=True)
class Room:
    """Something that is held at a temperature.

    Attributes:
        id: The room's name in the data.
        heating_type: How the room is heated.
        coverage: The share of the room's heat each source gives, by source id. At most 1
            in total; when it is less, the rest comes from somewhere else.
        kp: Proportional gain per °C.
        ki: Integral gain per °C per hour.
        priority: The room's weight when rooms share a source.
        evenness: How strongly the room's sources are pulled towards the same opening.
        price_strength: How far the wish moves when heat costs twice the average. 0 turns
            the price off for the room.
        comfort_band: °C from the setpoint where the price can move nothing any more.
        safety_band: °C from the setpoint that lets a sleeping room's valves be corrected.
        deadband: The smallest change a valve is moved for.
    """

    id: str
    heating_type: HeatingType
    coverage: Mapping[str, float]
    kp: float = 0.2
    ki: float = 0.005
    priority: float = 1.0
    evenness: float = 0.1
    price_strength: float = 1.0
    comfort_band: float = 0.5
    safety_band: float = 1.5
    deadband: float = 0.0


@dataclass(frozen=True, slots=True)
class Settings:
    """The settings that hold for the whole house. Times are in seconds.

    Attributes:
        step: The time between two steps of the control.
        hold_rate: The speed of the integral term while a room is held off its wish.
        hold_threshold: How far off its wish a room must be to count as held.
        room_weight: How strongly a room's relays take turns.
        circuit_weight: How strongly a circuit's relays take turns.
        min_open: How many taker relays should be open.
        min_open_per_circuit: Whether `min_open` holds in each taker circuit rather than for
            all of them together.
        min_open_weight: The pressure towards `min_open` in the allocation.
        max_open_weight: The pressure against more open than a circuit's `max_open`.
        block_after: How long the producer's pump stands still before sources are closed.
        release_after: How long the pump runs again before they are let go.
        missing_after: How many steps without a temperature before a room counts as
            unmeasured.
        failures_allowed: How many allocations in a row may fail before everything on
            automatic closes.
        closed_setpoint: The setpoint in °C a thermostat gets to stay closed.
        relief_enabled: Whether the relief circuits open when no taker does.
        relief_delay: How long the need must last before they open.
        relief_max: How long they stay open at most.
        relief_step: The time between two valves going back.
        relief_opening: How far they open.
        relief_rearm: Whether a new relief needs the need to have been gone in between.
    """

    step: float = 900.0
    hold_rate: float = 0.25
    hold_threshold: float = 0.05
    room_weight: float = 4.0
    circuit_weight: float = 1.0
    min_open: int = 1
    min_open_per_circuit: bool = False
    min_open_weight: float = 0.5
    max_open_weight: float = 0.5
    block_after: float = 120.0
    release_after: float = 5.0
    missing_after: int = 3
    failures_allowed: int = 3
    closed_setpoint: float = 7.0
    relief_enabled: bool = True
    relief_delay: float = 10.0
    relief_max: float = 120.0
    relief_step: float = 60.0
    relief_opening: float = 1.0
    relief_rearm: bool = True


@dataclass(frozen=True, slots=True)
class House:
    """Everything the control knows about a house.

    Attributes:
        circuits: The circuits.
        sources: The sources.
        rooms: The rooms.
        types: The settings of each heating type.
        settings: The settings of the whole house.
    """

    circuits: tuple[Circuit, ...] = ()
    sources: tuple[Source, ...] = ()
    rooms: tuple[Room, ...] = ()
    types: Mapping[HeatingType, TypeSettings] = field(default_factory=default_types)
    settings: Settings = field(default_factory=Settings)


@dataclass(frozen=True, slots=True)
class Problem:
    """One mistake in a house.

    Attributes:
        where: "circuit", "source", "room", "type" or "settings".
        id: The id of the thing the mistake is in, empty for the settings.
        code: What is wrong, one of the codes listed in `find_problems`.
        field: The setting it is about, empty when it is not about one.
        value: The offending value or the other id involved.
        low: The lowest value allowed, for the code "range".
        high: The highest value allowed, for the code "range".
    """

    where: str
    id: str
    code: str
    field: str = ""
    value: object = None
    low: float | None = None
    high: float | None = None


MAX_PRICE_WEIGHTS = 8
"""The number of price slots a heating type can weigh."""

RANGES: Mapping[str, Mapping[str, tuple[float, float]]] = {
    "type": {
        "hours_ahead": (1, 24),
        "payback_hours": (1, 24),
        "window_hours": (1, 24),
    },
    "circuit": {
        "max_open": (1, 20),
        "pump_start_delay": (0, 1800),
        "pump_run_on": (0, 1800),
    },
    "room": {
        "kp": (0, 5),
        "ki": (0, 1),
        "priority": (0.01, 1),
        "evenness": (0, 1),
        "price_strength": (0, 2),
        "comfort_band": (0, 3),
        "safety_band": (0, 5),
        "deadband": (0, 0.2),
    },
    "settings": {
        "step": (60, 3600),
        "hold_rate": (0, 1),
        "hold_threshold": (0.01, 0.5),
        "room_weight": (0, 10),
        "circuit_weight": (0, 10),
        "min_open": (1, 20),
        "min_open_weight": (0, 1),
        "max_open_weight": (0, 1),
        "block_after": (0, 1800),
        "release_after": (0, 1800),
        "missing_after": (1, 10),
        "failures_allowed": (1, 10),
        "closed_setpoint": (4, 15),
        "relief_delay": (0, 600),
        "relief_max": (0, 1800),
        "relief_step": (0, 600),
        "relief_opening": (0.1, 1),
    },
}
"""The lowest and highest value of every number in a house, by where it stands."""

_WHOLE = {"max_open", "min_open", "missing_after", "failures_allowed"}


def _ranges(where: str, id_: str, item: object) -> Iterable[Problem]:
    """Yield the numbers of ``item`` that are outside their range."""
    for name, (low, high) in RANGES[where].items():
        value = getattr(item, name)
        if value is None:
            continue
        fits = (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and low <= value <= high
            and (name not in _WHOLE or float(value).is_integer())
        )
        if not fits:
            yield Problem(where, id_, "range", name, value, low, high)


def _duplicates(where: str, ids: Iterable[str]) -> Iterable[Problem]:
    """Yield a problem for every id that is used more than once."""
    seen: set[str] = set()
    for id_ in ids:
        if id_ in seen:
            yield Problem(where, id_, "duplicate")
        seen.add(id_)


def _type_problems(house: House) -> Iterable[Problem]:
    """Yield the mistakes in the heating types."""
    for heating_type in HeatingType:
        settings = house.types.get(heating_type)
        if settings is None:
            yield Problem("type", heating_type, "missing")
            continue
        yield from _ranges("type", heating_type, settings)
        weights = settings.price_weights
        good = 0 < len(weights) <= MAX_PRICE_WEIGHTS and all(
            math.isfinite(weight) and 0 <= weight <= 1 for weight in weights
        )
        if not good or abs(sum(weights) - 1) > 1e-3:
            yield Problem("type", heating_type, "weights", "price_weights", weights)


def _source_problems(
    house: House, circuits: Mapping[str, Circuit]
) -> Iterable[Problem]:
    """Yield the mistakes in the circuits and sources."""
    yield from _duplicates("circuit", (circuit.id for circuit in house.circuits))
    yield from _duplicates("source", (source.id for source in house.sources))
    for circuit in house.circuits:
        yield from _ranges("circuit", circuit.id, circuit)
        if not circuit.heating_type.hydronic:
            if circuit.role is not Role.NONE:
                yield Problem("circuit", circuit.id, "electric_role", "role")
            if circuit.has_pump:
                yield Problem("circuit", circuit.id, "electric_pump", "has_pump")
    for source in house.sources:
        circuit_of = circuits.get(source.circuit)
        if circuit_of is None:
            yield Problem("source", source.id, "unknown_circuit", value=source.circuit)
        elif (
            not circuit_of.heating_type.hydronic
            and source.kind is not SourceKind.ON_OFF
        ):
            yield Problem("source", source.id, "electric_kind", "kind", source.kind)


def _room_problems(house: House, circuits: Mapping[str, Circuit]) -> Iterable[Problem]:
    """Yield the mistakes in the rooms."""
    sources = {source.id: source for source in house.sources}
    thermostats: set[str] = set()
    yield from _duplicates("room", (room.id for room in house.rooms))
    for room in house.rooms:
        yield from _ranges("room", room.id, room)
        if not room.coverage:
            yield Problem("room", room.id, "no_source", "coverage")
        for id_, share in room.coverage.items():
            source = sources.get(id_)
            if source is None:
                yield Problem("room", room.id, "unknown_source", "coverage", id_)
                continue
            if not (math.isfinite(share) and share > 0):
                yield Problem("room", room.id, "no_share", "coverage", id_)
            circuit = circuits.get(source.circuit)
            if circuit is not None and circuit.heating_type is not room.heating_type:
                yield Problem("room", room.id, "other_type", "coverage", id_)
            if source.kind is SourceKind.THERMOSTAT:
                if id_ in thermostats:
                    yield Problem("room", room.id, "shared_thermostat", "coverage", id_)
                thermostats.add(id_)
        total = sum(room.coverage.values())
        if not total <= 1 + 1e-6:
            yield Problem("room", room.id, "too_much", "coverage", total)


def _open_problems(house: House) -> Iterable[Problem]:
    """Yield the limits on open relays that cannot all be met."""
    low = house.settings.min_open
    takers = [circuit for circuit in house.circuits if circuit.role is Role.TAKER]
    total = 0
    for circuit in takers:
        count = sum(
            source.circuit == circuit.id and source.kind is SourceKind.ON_OFF
            for source in house.sources
        )
        most = count if circuit.max_open is None else min(count, circuit.max_open)
        total += most
        if house.settings.min_open_per_circuit and most < low:
            yield Problem("circuit", circuit.id, "too_few", "min_open", most)
    if takers and not house.settings.min_open_per_circuit and total < low:
        yield Problem("settings", "", "too_few", "min_open", total)


def find_problems(house: House) -> tuple[Problem, ...]:
    """List every mistake in a house.

    The codes are:

    - "range": a number is outside its range in `RANGES`.
    - "duplicate": an id is used twice.
    - "missing": a heating type has no settings.
    - "weights": the price weights are not up to eight numbers from 0 to 1 that sum to 1.
    - "electric_role", "electric_pump": an electric circuit has a role or a pump.
    - "electric_kind": an electric circuit has a source that is not on/off.
    - "unknown_circuit", "unknown_source": an id points at nothing.
    - "no_source": a room has no source.
    - "no_share": a source covers nothing of a room.
    - "other_type": a source heats with another type than the room.
    - "shared_thermostat": a thermostat is in two rooms.
    - "too_much": a room is covered by more than 1 in total.
    - "too_few": fewer relays can be open than should be.

    Args:
        house: The house to check.

    Returns:
        The problems, empty when the house can be used.
    """
    circuits = {circuit.id: circuit for circuit in house.circuits}
    return (
        *_type_problems(house),
        *_source_problems(house, circuits),
        *_room_problems(house, circuits),
        *_ranges("settings", "", house.settings),
        *_open_problems(house),
    )


def main() -> None:
    """Showcase a small house and the check of it."""
    box = Circuit("box", HeatingType.FLOOR, Role.TAKER, max_open=3)
    relays = (
        Source("relay_1", "box", SourceKind.ON_OFF),
        Source("relay_2", "box", SourceKind.ON_OFF),
    )
    kitchen = Room("kitchen", HeatingType.FLOOR, {"relay_1": 0.6, "relay_2": 0.4})
    hall = Room("hall", HeatingType.FLOOR, {"relay_2": 0.8, "relay_3": 0.4}, kp=9.0)

    good = find_problems(House((box,), relays, (kitchen,)))
    bad = find_problems(House((box,), relays, (kitchen, hall)))

    print(f"kitchen alone: {len(good)} problems")
    for problem in bad:
        print(f"with the hall: {problem.id}: {problem.code} {problem.field}")


if __name__ == "__main__":
    main()
