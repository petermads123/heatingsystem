"""Finds how far each source opens when rooms share sources.

The openings ``u`` from 0 to 1 make this sum as small as possible::

    A   sum over rooms: priority * (wish - heat)^2
    B + sum over rooms: priority * evenness * sum over its sources: (u - mean u)^2
    C + weight * max(0, least - open)^2     for each group that should be open enough
    D + weight * max(0, open - most)^2      for each group that should not be too open

``heat`` is the average of the openings of the room's sources, weighted by their coverage, and
``open`` is the sum of the openings in the group. C and D are pressures and no guarantee: they
are weighed against the rooms' wishes. A source with a known opening is a constant.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import lsq_linear

from heatingsystem._validation import between

_RIDGE = 1e-4
"""Pulls every opening faintly towards 0, so there is always exactly one answer."""


@dataclass(frozen=True, slots=True)
class Demand:
    """What one room wants from its sources.

    Attributes:
        wish: The wish for heat, from 0 to 1.
        coverage: The share of the room's heat each source gives, by source id.
        priority: The room's weight, above 0.
        evenness: How strongly its sources are pulled towards the same opening.
    """

    wish: float
    coverage: Mapping[str, float]
    priority: float = 1.0
    evenness: float = 0.0


@dataclass(frozen=True, slots=True)
class Group:
    """Sources that are counted together against a limit.

    Attributes:
        sources: The ids of the sources.
        limit: The number of open sources the limit is at.
        weight: The pressure towards the limit.
    """

    sources: tuple[str, ...]
    limit: float
    weight: float


def heat_from(coverage: Mapping[str, float], openings: Mapping[str, float]) -> float:
    """Return the heat a room gets from its sources, from 0 to 1.

    Args:
        coverage: The share of the room's heat each source gives, by source id.
        openings: The opening of each source. A source that is not in it is closed.

    Returns:
        The average opening, weighted by the coverage; 0 when nothing covers the room.
    """
    total = sum(coverage.values())
    if total <= 0:
        return 0.0
    return (
        sum(share * openings.get(id_, 0.0) for id_, share in coverage.items()) / total
    )


class _Rows:
    """The least-squares problem, one row at a time."""

    def __init__(self, free: Sequence[str], fixed: Mapping[str, float]) -> None:
        self.column = {id_: index for index, id_ in enumerate(free)}
        self.fixed = fixed
        self.upper = [1.0] * len(free)
        self.rows: list[dict[int, float]] = []
        self.targets: list[float] = []

    def add(
        self,
        terms: Mapping[str, float],
        target: float,
        weight: float,
        slack: tuple[float, float] | None = None,
    ) -> None:
        """Add ``weight * (terms - target)^2``, with a slack of a sign and a size."""
        scale = float(np.sqrt(weight))
        row: dict[int, float] = {}
        for id_, factor in terms.items():
            if id_ in self.column:
                row[self.column[id_]] = scale * factor
            else:
                target -= factor * self.fixed.get(id_, 0.0)
        if slack is not None:
            sign, size = slack
            row[len(self.upper)] = scale * sign
            self.upper.append(size)
        self.rows.append(row)
        self.targets.append(scale * target)

    def solve(self) -> list[float]:
        """Return the values that make the sum smallest."""
        matrix = np.zeros((len(self.rows), len(self.upper)))
        for index, row in enumerate(self.rows):
            for column, value in row.items():
                matrix[index, column] = value
        result = lsq_linear(
            matrix, np.array(self.targets), bounds=(0.0, self.upper), method="bvls"
        )
        if not result.success:
            raise ArithmeticError(f"the allocation found no answer: {result.message}")
        return [float(value) for value in result.x]


def allocate(
    demands: Sequence[Demand],
    fixed: Mapping[str, float] | None = None,
    at_least: Sequence[Group] = (),
    at_most: Sequence[Group] = (),
) -> dict[str, float]:
    """Find the openings that fit the rooms' wishes best.

    Args:
        demands: What each room wants.
        fixed: The openings that are already decided, by source id.
        at_least: Groups that should have at least ``limit`` sources open.
        at_most: Groups that should have at most ``limit`` sources open.

    Returns:
        The opening from 0 to 1 of every source a room uses, and of every fixed one.

    Raises:
        ValueError: If a wish or a fixed opening is outside 0 to 1, or a priority is not
            above 0.
        ArithmeticError: If the calculation finds no answer.
    """
    known = {
        id_: between(f"fixed opening of {id_}", value, 0.0, 1.0)
        for id_, value in (fixed or {}).items()
    }
    free = [
        id_
        for id_ in dict.fromkeys(id_ for demand in demands for id_ in demand.coverage)
        if id_ not in known
    ]
    if not free:
        return known
    rows = _Rows(free, known)
    for demand in demands:
        wish = between("wish", demand.wish, 0.0, 1.0)
        priority = between("priority", demand.priority, 1e-9)
        total = sum(demand.coverage.values())
        rows.add(
            {id_: share / total for id_, share in demand.coverage.items()},
            wish,
            priority,
        )
        count = len(demand.coverage)
        if demand.evenness > 0 and count > 1:
            for id_ in demand.coverage:
                spread = dict.fromkeys(demand.coverage, -1 / count)
                spread[id_] += 1
                rows.add(spread, 0.0, priority * demand.evenness)
    for group in at_least:
        if group.weight > 0 and any(id_ in rows.column for id_ in group.sources):
            terms = dict.fromkeys(group.sources, 1.0)
            rows.add(terms, group.limit, group.weight, (-1.0, float(len(terms))))
    for group in at_most:
        if group.weight > 0 and any(id_ in rows.column for id_ in group.sources):
            terms = dict.fromkeys(group.sources, 1.0)
            rows.add(terms, group.limit, group.weight, (1.0, float(group.limit)))
    for id_ in free:
        rows.add({id_: 1.0}, 0.0, _RIDGE**2)
    answer = rows.solve()
    return known | {
        id_: min(1.0, max(0.0, answer[index])) for index, id_ in enumerate(free)
    }


def main() -> None:
    """Showcase two rooms that share a relay, and a box that must take some heat."""
    warm = Demand(wish=0.6, coverage={"relay": 1.0}, priority=1.0)
    cool = Demand(wish=0.2, coverage={"relay": 1.0}, priority=0.7)
    small = [Demand(wish=0.1, coverage={f"relay_{n}": 1.0}) for n in (1, 2, 3)]
    box = Group(("relay_1", "relay_2", "relay_3"), limit=1, weight=0.5)

    shared = allocate([warm, cool])
    pressed = allocate(small, at_least=[box])

    print(f"wishes of 60% and 20% on one relay: {shared['relay']:.1%}")
    for id_, opening in pressed.items():
        print(f"wish of 10%, one relay should be open: {id_} {opening:.1%}")


if __name__ == "__main__":
    main()
