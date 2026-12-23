"""The guards around the calculation: sleep, a still producer, a circuit pump and relief.

They count time in seconds that the caller passes in, and hold no clock of their own.
"""

from collections.abc import Collection, Mapping
from enum import StrEnum
from typing import Any

from heatingsystem._validation import clamp


class SleepLock:
    """Holds a room's valves still while somebody sleeps there.

    Attributes:
        opening: The opening before the limit for sleep, or None when nothing is locked.
        setpoint: The setpoint from bedtime, which holds until everybody is up.
        since: Hours since the opening was last corrected, or None before the first time.
    """

    def __init__(self) -> None:
        """Create a lock that is open."""
        self.opening: float | None = None
        self.setpoint: float | None = None
        self.since: float | None = None

    @property
    def locked(self) -> bool:
        """Whether the valves are locked."""
        return self.opening is not None

    def lock(self, opening: float, setpoint: float | None) -> None:
        """Lock the valves, when somebody falls asleep.

        Args:
            opening: The opening to lock on, the integral term.
            setpoint: The room's setpoint now.
        """
        self.opening = clamp(opening)
        self.setpoint = setpoint
        self.since = None

    def release(self) -> None:
        """Let the valves go, when nobody sleeps any more."""
        self.opening = self.setpoint = self.since = None

    def may_correct(self, error: float, band: float, hours: float, rest: float) -> bool:
        """Count the time and say whether the opening should be corrected now.

        Args:
            error: The setpoint minus the temperature, in °C.
            band: How far off the temperature may be.
            hours: The time since the step before.
            rest: The least time between two corrections, in hours.

        Returns:
            True when the room is outside the band and the latest correction is old enough.
        """
        if self.since is not None:
            self.since += hours
        return abs(error) > band and (self.since is None or self.since >= rest - 1e-9)

    def correct(self, opening: float) -> None:
        """Lock on a new opening.

        Args:
            opening: The new opening.
        """
        self.opening = clamp(opening)
        self.since = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return the lock as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {
            "opening": self.opening,
            "setpoint": self.setpoint,
            "since": self.since,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored lock.

        Args:
            data: What `to_dict` returned.
        """
        self.opening = data["opening"]
        self.setpoint = data["setpoint"]
        self.since = data["since"]


class Blocking:
    """Closes the hydronic sources while the producer's pump stands still.

    Attributes:
        blocked: Whether they are closed now.
    """

    def __init__(self) -> None:
        """Create a blocking that is not in force."""
        self.blocked = False
        self._seconds = 0.0

    def update(
        self,
        pump_on: bool | None,
        online: bool,
        seconds: float,
        block_after: float,
        release_after: float,
    ) -> bool:
        """Count the time and return whether the sources are blocked.

        Args:
            pump_on: Whether the producer's pump runs, or None when it is not known for the
                moment, which changes nothing.
            online: Whether the producer can be reached. When it cannot, nothing is blocked.
            seconds: The time since the update before.
            block_after: How long the pump stands still before the sources are blocked.
            release_after: How long it runs again before they are let go.

        Returns:
            Whether the sources are blocked now.
        """
        if not online:
            self.blocked = False
            self._seconds = 0.0
        elif pump_on is not None:
            if pump_on is not self.blocked:
                self._seconds = 0.0
            else:
                self._seconds += seconds
                if self._seconds >= (release_after if self.blocked else block_after):
                    self.blocked = not self.blocked
                    self._seconds = 0.0
        return self.blocked

    def to_dict(self) -> dict[str, Any]:
        """Return the state as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {"blocked": self.blocked, "seconds": self._seconds}

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored state.

        Args:
            data: What `to_dict` returned.
        """
        self.blocked = bool(data["blocked"])
        self._seconds = float(data["seconds"])


class CircuitPump:
    """Says when a circuit's own circulation pump runs.

    The pump waits after the first source opens, so a slow valve is open before it starts, and
    runs on after the last one closes.

    Attributes:
        wanted: Whether the pump should run, or None before that is known.
    """

    def __init__(self) -> None:
        """Create a pump nothing is known about."""
        self.wanted: bool | None = None
        self._seconds = 0.0

    def update(
        self,
        sources: Collection[bool | None],
        pump_on: bool | None,
        seconds: float,
        start_delay: float,
        run_on: float,
    ) -> bool | None:
        """Count the time and return whether the pump should run.

        Args:
            sources: Whether each source of the circuit is open, None for one that cannot be
                reached. When none can be reached the pump stops at once.
            pump_on: Whether the pump runs now, which the first update starts from.
            seconds: The time since the update before.
            start_delay: Seconds from the first source opens to the pump starts.
            run_on: Seconds from the last source closes to the pump stops.

        Returns:
            Whether the pump should run, or None while that is not known.
        """
        if self.wanted is None:
            self.wanted = pump_on
        needed = any(source is True for source in sources)
        if all(source is None for source in sources):
            self.wanted = False
            self._seconds = 0.0
        elif needed is self.wanted:
            self._seconds = 0.0
        else:
            self._seconds += seconds
            if self._seconds >= (start_delay if needed else run_on):
                self.wanted = needed
                self._seconds = 0.0
        return self.wanted

    def to_dict(self) -> dict[str, Any]:
        """Return the state as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {"wanted": self.wanted, "seconds": self._seconds}

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored state.

        Args:
            data: What `to_dict` returned.
        """
        self.wanted = data["wanted"]
        self._seconds = float(data["seconds"])


class ReliefPhase(StrEnum):
    """Where a relief is."""

    IDLE = "idle"
    WAITING = "waiting"
    OPEN = "open"
    RETURNING = "returning"


class Relief:
    """Opens the relief valves for a short time when nothing takes the producer's heat.

    Attributes:
        phase: Where the relief is.
        held: The valves that are held open, in the order they go back.
        armed: Whether a new relief may start.
    """

    def __init__(self) -> None:
        """Create a relief that is not in force."""
        self.phase = ReliefPhase.IDLE
        self.held: list[str] = []
        self.armed = True
        self._seconds = 0.0

    def update(
        self,
        needed: bool | None,
        valves: Mapping[str, float],
        seconds: float,
        delay: float,
        longest: float,
        step: float,
        rearm: bool,
    ) -> frozenset[str]:
        """Count the time and return the valves that are held open.

        Args:
            needed: Whether the producer makes heat nothing takes, or None when that is not
                known for the moment. None starts nothing and ends nothing.
            valves: The valves that may be opened, with the opening they go back to.
            seconds: The time since the update before.
            delay: How long the need must last before the valves open.
            longest: How long they stay open at most.
            step: The time between two valves going back, the least open first.
            rearm: Whether a new relief needs the need to have been gone in between.

        Returns:
            The ids of the valves that are held open now.
        """
        self._seconds += seconds
        if needed is False or not rearm:
            self.armed = True
        if self.phase is ReliefPhase.OPEN and (
            needed is False or self._seconds >= longest
        ):
            self.held.sort(key=lambda id_: valves.get(id_, 0.0))
            self.held = self.held[1:]
            self._enter(ReliefPhase.RETURNING)
        elif self.phase is ReliefPhase.RETURNING and self._seconds >= step:
            self.held = self.held[1:]
            self._seconds = 0.0
        if self.phase is ReliefPhase.RETURNING and not self.held:
            self._enter(ReliefPhase.IDLE)
        if self.phase is ReliefPhase.WAITING and needed is not True:
            self._enter(ReliefPhase.IDLE)
        if self.phase is ReliefPhase.IDLE and needed is True and self.armed:
            self._enter(ReliefPhase.WAITING)
        if self.phase is ReliefPhase.WAITING and self._seconds >= delay and valves:
            self.held = list(valves)
            self.armed = False
            self._enter(ReliefPhase.OPEN)
        return frozenset(self.held)

    def _enter(self, phase: ReliefPhase) -> None:
        """Go to a phase and start its time over."""
        self.phase = phase
        self._seconds = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return the state as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {
            "phase": self.phase.value,
            "held": list(self.held),
            "armed": self.armed,
            "seconds": self._seconds,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored state.

        Args:
            data: What `to_dict` returned.

        Raises:
            ValueError: If the stored phase does not exist.
        """
        self.phase = ReliefPhase(data["phase"])
        self.held = [str(id_) for id_ in data["held"]]
        self.armed = bool(data["armed"])
        self._seconds = float(data["seconds"])


def main() -> None:
    """Showcase a relief while no floor relay is open."""
    relief = Relief()
    valves = {"east": 0.3, "west": 0.1}
    seconds = 30.0

    phases = []
    for minute in range(8):
        held = relief.update(minute < 7, valves, seconds, 10.0, 120.0, 60.0, True)
        phases.append((relief.phase, sorted(held)))

    for index, (phase, held_now) in enumerate(phases):
        print(f"{index * seconds:.0f} s: {phase}, held open: {held_now}")


if __name__ == "__main__":
    main()
