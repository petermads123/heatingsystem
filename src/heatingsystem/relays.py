"""Turns openings into on and off, by looking back and by letting relays take turns.

A relay can only be on or off, so its opening is the share of the time it should be on. Each
step every relay is owed the part of its opening it has not had within its window. The relays
that bring what is owed closest to zero for the relay, for each room and for each circuit go
on. So the relays of a room take turns while one at a time can give the room what it needs, and
overlap when it needs more.
"""

from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any

from heatingsystem._validation import between


class LookBack:
    """How much a relay has been on within its window.

    Only the time that is recorded counts, so a pause leaves the relay where it was.
    """

    def __init__(self, hours: float) -> None:
        """Create an empty look-back.

        Args:
            hours: The length of the window.

        Raises:
            ValueError: If ``hours`` is not above 0.
        """
        self.hours = between("hours", hours, 1e-6)
        self._parts: deque[tuple[float, float]] = deque()

    def record(self, hours: float, on_hours: float) -> None:
        """Add the latest time.

        Args:
            hours: How long it was.
            on_hours: How much of it the relay was on.

        Raises:
            ValueError: If ``hours`` is negative or ``on_hours`` is more than ``hours``.
        """
        length = between("hours", hours, 0.0)
        on = between("on_hours", on_hours, 0.0, length + 1e-9)
        if length > 0:
            self._parts.append((length, min(on, length)))
        self.resize(self.hours)

    def resize(self, hours: float) -> None:
        """Change the length of the window and drop what falls outside it.

        Args:
            hours: The new length.
        """
        self.hours = between("hours", hours, 1e-6)
        surplus = sum(length for length, _ in self._parts) - self.hours
        while surplus > 1e-9:
            length, on = self._parts.popleft()
            if length > surplus:
                left = length - surplus
                self._parts.appendleft((left, on * left / length))
            surplus -= length

    def latest(self, hours: float) -> tuple[float, float]:
        """Return the recorded time and the time on within the latest ``hours``.

        Args:
            hours: How far to look back.

        Returns:
            The recorded hours, at most ``hours``, and how many of them were on.
        """
        covered = on_total = 0.0
        for length, on in reversed(self._parts):
            part = min(length, hours - covered)
            if part <= 0:
                break
            covered += part
            on_total += on * part / length
        return covered, on_total

    @property
    def share(self) -> float | None:
        """The share of the recorded window the relay was on, None before the first."""
        covered, on = self.latest(self.hours)
        return on / covered if covered > 0 else None

    def owed(self, opening: float, step_hours: float) -> float:
        """Return how many steps of being on the relay is owed, this step included.

        Args:
            opening: The share of the time it should be on.
            step_hours: The length of the coming step.

        Returns:
            The steps owed, below 0 when it has been on too much.
        """
        covered, on = self.latest(max(0.0, self.hours - step_hours))
        return (opening * (covered + step_hours) - on) / step_hours

    def to_dict(self) -> dict[str, Any]:
        """Return the look-back as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {"parts": [[length, on] for length, on in self._parts]}

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored look-back.

        Args:
            data: What `to_dict` returned.

        Raises:
            ValueError: If a stored part is not valid.
        """
        self._parts.clear()
        for length, on in data["parts"]:
            self.record(length, on)


def choose_relays(
    owed: Mapping[str, float],
    rooms: Sequence[Mapping[str, float]],
    circuits: Sequence[Sequence[str]],
    room_weight: float,
    circuit_weight: float,
) -> dict[str, bool]:
    """Choose the relays that are on in the coming step.

    One relay at a time goes on, always the one that brings the sum of the squares of what is
    owed furthest down, until no relay brings it down any more.

    Args:
        owed: The steps each relay is owed, from `LookBack.owed`.
        rooms: The coverage of each room, by source id.
        circuits: The relays of each circuit.
        room_weight: How strongly a room's relays take turns.
        circuit_weight: How strongly a circuit's relays take turns.

    Returns:
        Whether each relay in ``owed`` is on.
    """
    groups: list[tuple[float, dict[str, float]]] = [(1.0, {id_: 1.0}) for id_ in owed]
    for coverage in rooms:
        total = sum(coverage.values())
        shares = {id_: share / total for id_, share in coverage.items() if id_ in owed}
        groups.append((room_weight, shares))
    for circuit in circuits:
        groups.append((circuit_weight, {id_: 1.0 for id_ in circuit if id_ in owed}))
    balances = [
        sum(share * owed[id_] for id_, share in shares.items()) for _, shares in groups
    ]
    on = dict.fromkeys(owed, False)
    while True:
        best, best_gain = None, 1e-9
        for id_, is_on in on.items():
            if is_on:
                continue
            gain = sum(
                weight * shares[id_] * (2 * balance - shares[id_])
                for (weight, shares), balance in zip(groups, balances, strict=True)
                if id_ in shares
            )
            if gain > best_gain:
                best, best_gain = id_, gain
        if best is None:
            return on
        on[best] = True
        for index, (_, shares) in enumerate(groups):
            balances[index] -= shares.get(best, 0.0)


def main() -> None:
    """Showcase two relays that share a room and take turns."""
    openings = {"relay_1": 0.5, "relay_2": 0.5}
    room = {"relay_1": 0.5, "relay_2": 0.5}
    step_hours = 0.25
    looks = {id_: LookBack(hours=8.0) for id_ in openings}

    history = []
    for _ in range(8):
        owed = {id_: looks[id_].owed(openings[id_], step_hours) for id_ in openings}
        on = choose_relays(owed, [room], [list(openings)], 4.0, 1.0)
        for id_, is_on in on.items():
            looks[id_].record(step_hours, step_hours if is_on else 0.0)
        history.append(on)

    for id_ in openings:
        print(id_, "".join("#" if step[id_] else "." for step in history))


if __name__ == "__main__":
    main()
