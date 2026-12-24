"""Plans when every source is open in the hours ahead, for all rooms at once.

What a room gets in the hours ahead is given: its wish for the whole period, less what it has
had already. Only when that cannot be done does it get something else, the nearest there is:
when it is missing more than there are hours for, when it has had too much, or when rooms that
share a source need different amounts, and then they meet by priority.

The plan decides when. The hours ahead are cut into slots, and the plan is the opening of every
source in every slot, from 0 to 1, that gives the rooms their amounts and makes this sum over
the hours ahead as small as possible::

    A   sum over rooms: priority * balance^2
    B + sum over rooms: priority * evenness * sum over its sources: lead^2
    C + price_weight * sum over rooms: cost * heat
    D + weight * max(0, least - open)^2     for each group that should be open enough
    E + weight * max(0, open - most)^2      for each group that should not be too open
    F + switch_weight * (2 * the relays that close + the squared moves of the valves)

``heat`` is the average of the openings of the room's sources, weighted by their coverage.
``balance`` is the hours of full heat the room has had more than its wish, and ``lead`` the
hours a source has been open more than the average of the room's sources. Both are counted from
before the plan starts to the end of each slot. So the relays of a room take turns while one at
a time can give the room what it needs, and overlap when it needs more. ``open`` is the sum of
the openings in the group. The sum is weighed together, so nothing in it is a guarantee.

A relay that opens closes again, so its two switches are counted when it closes. Were the
opening to cost something too, a cold room would wait for its heat for no reason.

A relay can only be on or off. The slots are therefore settled one at a time, the first one
first: the best openings are found as if the relays could be partly open, and then the slot
gets the relays on that cost the least when the slots after it make up for the difference.
What they can make up is an estimate, but for the first slot, the one that is carried out, it
is found exactly. A relay is on for whole slots, so its rooms get their amounts to the nearest
slot.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import lsq_linear

from heatingsystem._validation import between

type Floats = NDArray[np.float64]
type Flags = NDArray[np.bool_]

_RIDGE = 2e-5
"""Pulls every opening faintly towards 0, so there is always exactly one answer."""

_GLIDE = 20.0
"""How much more the squared move of a valve costs than a relay that switches, so a valve
glides instead of following every small change in the wish."""

_FIRMNESS = 20.0
"""How hard `_Problem.fulfil` corrects a missing amount in each round. It changes how fast the
amounts are met, not what the plan is."""

_CLOSE = 0.005
"""The hours of full heat an amount may be off when it counts as met."""

_MOST_CORRECTIONS = 12

_TOLERANCE = 1e-7
_MOST_ROUNDS = 200
"""Where `_Problem.solve` stops. Every round is better than the one before, so what is found
by then can be used."""


@dataclass(frozen=True, slots=True)
class PlannedRoom:
    """What one room asks of the plan.

    Attributes:
        wish: The wish for heat, from 0 to 1, that holds for every slot.
        coverage: The share of the room's heat each source gives, by source id.
        costs: What heat costs in each slot. The number of them is how far the room is
            planned.
        balance: The hours of full heat the room has had more than its wish before the plan
            starts, below 0 when it has had less.
        priority: The room's weight, above 0.
        evenness: How strongly its sources are pulled towards the same number of open hours.
    """

    wish: float
    coverage: Mapping[str, float]
    costs: Sequence[float]
    balance: float = 0.0
    priority: float = 1.0
    evenness: float = 0.0


@dataclass(frozen=True, slots=True)
class PlannedSource:
    """What the plan has to know about a source.

    Attributes:
        on_off: Whether it can only be fully open or closed.
        before: Its opening just before the plan starts.
        hours: The hours of fully open it has had before the plan starts.
        fixed: The opening it has whatever the plan says, or None when the plan decides.
    """

    on_off: bool
    before: float = 0.0
    hours: float = 0.0
    fixed: float | None = None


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


class _Problem:
    """The sum in the module's docstring, with the openings as one vector.

    The openings are ordered by source and then by slot. Everything but D and E is
    ``x @ self.square @ x / 2 + self.slope @ x``. That holds the rooms to their amounts too:
    every room has a pull towards its amount, which `fulfil` corrects until the amount is met.
    """

    def __init__(self, sources: int, slots: int, hours: float) -> None:
        self.shape = (sources, slots)
        self.hours = hours
        self._square = np.zeros((sources, sources, slots, slots))
        self._slope = np.zeros((sources, slots))
        self.groups: list[tuple[NDArray[np.intp], float, float]] = []
        self._heats: list[Floats] = []
        self._needs: list[float] = []
        self._priorities: list[float] = []
        for source in range(sources):
            np.fill_diagonal(self._square[source, source], _RIDGE)

    def add_room(
        self,
        room: PlannedRoom,
        sources: Mapping[str, PlannedSource],
        column: Mapping[str, int],
        price_weight: float,
    ) -> None:
        """Add the amount of one room, and A, B and C."""
        count, hours = len(room.costs), self.hours
        total = sum(room.coverage.values())
        if total <= 0 or not count:
            return
        cover = np.zeros(self.shape[0])
        for id_, share in room.coverage.items():
            cover[column[id_]] = share / total
        heat = np.zeros(self.shape)
        heat[:, :count] = hours * cover[:, None]
        self._heats.append(heat.reshape(-1))
        self._needs.append(room.wish * count * hours - room.balance)
        self._priorities.append(room.priority)
        until = np.tri(count)
        ends = hours * np.arange(1, count + 1)
        self._slope[:, :count] += price_weight * hours * np.outer(cover, room.costs)

        def add(weight: float, pairs: Floats, start: Floats) -> None:
            """Add the squares of some open hours, one for the end of each slot.

            ``pairs`` is what each pair of sources counts in the square, and ``start`` what
            the hours are at the end of each slot before anything is opened.
            """
            self._square[:, :, :count, :count] += np.multiply.outer(
                pairs, 2 * weight * hours**3 * until.T @ until
            )
            self._slope[:, :count] += 2 * weight * hours**2 * start @ until

        add(
            room.priority,
            np.outer(cover, cover),
            np.outer(cover, room.balance - room.wish * ends),
        )
        turns = [id_ for id_ in room.coverage if sources[id_].fixed is None]
        if len(turns) > 1:
            own = np.array([column[id_] for id_ in turns])
            apart = np.zeros((self.shape[0], self.shape[0]))
            apart[np.ix_(own, own)] = np.eye(len(own)) - 1 / len(own)
            had = np.zeros(self.shape[0])
            had[own] = [sources[id_].hours for id_ in turns]
            add(
                room.priority * room.evenness,
                apart,
                np.outer(apart @ had, np.ones(count)),
            )

    def add_moves(self, source: int, before: float, count: int, weight: float) -> None:
        """Add F for a valve."""
        moves = np.eye(count) - np.eye(count, k=-1)
        self._square[source, source, :count, :count] += 2 * weight * moves.T @ moves
        self._slope[source, 0] -= 2 * weight * before

    def add_group(self, sources: Sequence[int], limit: float, weight: float) -> None:
        """Add D, or E when the weight is below 0."""
        self.groups.append((np.array(sources, np.intp), limit, weight * self.hours))

    def finish(self) -> None:
        """Turn what was added into one matrix and one vector."""
        size = self.shape[0] * self.shape[1]
        self.heats = np.array(self._heats).reshape(-1, size)
        self.square = self._square.transpose(0, 2, 1, 3).reshape(size, size)
        self.square += 2 * _FIRMNESS * self.heats.T @ self.heats
        self.slope = self._slope.reshape(size)
        self._plain = self.slope
        self._pull = np.zeros(len(self._needs))

    def value(self, x: Floats) -> float:
        """Return the sum for these openings, without F for the relays."""
        total = float(x @ (self.square @ x) / 2 + self.slope @ x)
        table = x.reshape(self.shape)
        for sources, limit, weight in self.groups:
            wrong = _excess(table[sources].sum(axis=0), limit, weight)
            total += abs(weight) * float(wrong @ wrong)
        return total

    def gradient(self, x: Floats, skip: int | None = None) -> Floats:
        """Return the gradient, without the groups in the slot ``skip``."""
        gradient = self.square @ x + self.slope
        table, slopes = x.reshape(self.shape), gradient.reshape(self.shape)
        for sources, limit, weight in self.groups:
            wrong = _excess(table[sources].sum(axis=0), limit, weight)
            if skip is not None:
                wrong[skip] = 0.0
            slopes[sources] -= 2 * weight * wrong
        return gradient

    def curve(
        self, x: Floats, index: NDArray[np.intp], skip: int | None = None
    ) -> Floats:
        """Return the Hessian of some openings, without the groups in the slot ``skip``."""
        curve = self.square[np.ix_(index, index)]
        place = np.full(x.size, -1)
        place[index] = np.arange(index.size)
        table, places = x.reshape(self.shape), place.reshape(self.shape)
        for sources, limit, weight in self.groups:
            wrong = _excess(table[sources].sum(axis=0), limit, weight)
            for slot in np.flatnonzero(wrong):
                own = places[sources, slot]
                own = own[own >= 0]
                if slot != skip and own.size:
                    curve[np.ix_(own, own)] += 2 * abs(weight)
        return curve

    def amounts(self, x: Floats, free: Flags) -> Floats:
        """Return the hours of full heat each room is to get: the nearest it can to its need.

        Args:
            x: The openings.
            free: Which of them may be changed. The others give what they give.

        Returns:
            One amount per room. Rooms that cannot all have theirs meet by priority.
        """
        given: Floats = self.heats @ np.where(free, 0.0, x)
        # Slots of a source that give the same rooms heat are alike: only their number counts.
        kinds, number = np.unique(self.heats[:, free], axis=1, return_counts=True)
        if not number.size:
            return given
        root = np.sqrt(self._priorities)
        found = lsq_linear(
            root[:, None] * kinds,
            root * (np.array(self._needs) - given),
            (0.0, number.astype(np.float64)),
            method="bvls",
        )
        amounts: Floats = given + kinds @ found.x
        return amounts

    def fulfil(self, x: Floats, free: Flags) -> Floats:
        """Return the openings that give every room its amount and make the sum smallest.

        This is the method of multipliers: the sum is solved, and the pull of every room that
        is off its amount is corrected, until all of them have it.

        Args:
            x: The openings to start from.
            free: Which of them may be changed.

        Returns:
            The openings.
        """
        if not self._needs:
            return self.solve(x, free)
        amounts = self.amounts(x, free)
        for _ in range(_MOST_CORRECTIONS):
            self.slope = self._plain + self.heats.T @ (
                self._pull - 2 * _FIRMNESS * amounts
            )
            x = self.solve(x, free)
            off = self.heats @ x - amounts
            if np.abs(off).max() < _CLOSE:
                break
            self._pull = self._pull + 2 * _FIRMNESS * off
        return x

    def solve(self, x: Floats, free: Flags) -> Floats:
        """Return the openings from 0 to 1 that make the sum smallest.

        This is Newton's method with every step cut off at 0 and 1.

        Args:
            x: The openings to start from.
            free: Which of them may be changed.

        Returns:
            The openings.
        """
        value = self.value(x)
        for _ in range(_MOST_ROUNDS):
            gradient = self.gradient(x)
            moves = np.flatnonzero(_movable(x, gradient, free))
            if not moves.size or np.abs(gradient[moves]).max() < _TOLERANCE:
                return x
            step = np.zeros_like(x)
            step[moves] = cho_solve(cho_factor(self.curve(x, moves)), -gradient[moves])
            size = 1.0
            while True:
                tried = np.clip(x + size * step, 0.0, 1.0)
                found = self.value(tried)
                if found < value or size < 1e-6:
                    break
                size /= 2
            if found > value - _TOLERANCE:
                return x
            x, value = tried, found
        return x

    def settle(
        self,
        x: Floats,
        free: Flags,
        slot: int,
        relays: NDArray[np.intp],
        before: Floats,
        switch_weight: float,
    ) -> Floats:
        """Return which relays are on in a slot, given the best openings.

        The slots after it are taken to make up for the difference, as far as their openings
        are not already 0 or 1.

        Args:
            x: The best openings.
            free: Which openings may be changed.
            slot: The slot.
            relays: The relays to choose between.
            before: Whether each of them was on in the slot before, 0 or 1.
            switch_weight: The cost of a relay that switches.

        Returns:
            0 or 1 for each of the relays.
        """
        gradient = self.gradient(x, skip=slot)
        chosen = relays * self.shape[1] + slot
        later = _movable(x, gradient, free)
        later[chosen] = False
        rest = np.flatnonzero(later)
        count = chosen.size
        curves = self.curve(x, np.concatenate([chosen, rest]), skip=slot)
        slope, curve = gradient[chosen], curves[:count, :count]
        if rest.size:
            link = curves[count:, :count]
            curve = curve - link.T @ cho_solve(cho_factor(curves[count:, count:]), link)
        table = x.reshape(self.shape)
        groups = []
        for sources, limit, weight in self.groups:
            others = np.setdiff1d(sources, relays)
            opened = float(table[others, slot].sum())
            groups.append((np.isin(relays, sources), limit - opened, weight))

        def cost(on: Floats) -> float:
            away = on - x[chosen]
            total = float(slope @ away + away @ curve @ away / 2)
            total += _closing(before, on, switch_weight)
            for own, limit, weight in groups:
                wrong = _excess(on[own].sum(), limit, weight)
                total += abs(weight) * float(wrong * wrong)
            return total

        flips = [
            list(some)
            for count in (1, 2)
            for some in combinations(range(len(relays)), count)
        ]
        on = np.round(x[chosen])
        best = cost(on)
        while flips:
            tried = []
            for some in flips:
                other = on.copy()
                other[some] = 1 - other[some]
                tried.append(other)
            costs = [cost(other) for other in tried]
            index = int(np.argmin(costs))
            if costs[index] >= best - 1e-9:
                break
            on, best = tried[index], costs[index]
        return on

    def improve(
        self,
        x: Floats,
        free: Flags,
        chosen: NDArray[np.intp],
        before: Floats,
        switch_weight: float,
    ) -> Floats:
        """Return the openings with better relays on in a slot, as long as there are any.

        Every try finds the best openings after the slot, so it takes far longer than
        `settle` and starts from what that found.

        Args:
            x: The openings, with the relays of the slot on or off.
            free: Which openings after the slot may be changed.
            chosen: Where the relays of the slot are in ``x``.
            before: Whether each of them was on in the slot before, 0 or 1.
            switch_weight: The cost of a relay that switches.

        Returns:
            The openings.
        """

        def cost(tried: Floats) -> float:
            return self.value(tried) + _closing(before, tried[chosen], switch_weight)

        x = self.solve(x, free)
        best = cost(x)
        while True:
            others = []
            for relay in chosen:
                other = x.copy()
                other[relay] = 1 - other[relay]
                others.append(self.solve(other, free))
            costs = [cost(other) for other in others]
            index = int(np.argmin(costs))
            if costs[index] >= best - _TOLERANCE:
                return x
            x, best = others[index], costs[index]


def _closing(before: Floats, on: Floats, switch_weight: float) -> float:
    """Return the cost of the relays that close: their two switches."""
    return 2 * switch_weight * float(np.maximum(before - on, 0.0).sum())


def _excess(opened: Floats | float, limit: float, weight: float) -> NDArray[np.float64]:
    """Return how far an open count is past a limit: under it when the weight is above 0."""
    return np.maximum(0.0, limit - opened if weight > 0 else opened - limit)


def _movable(x: Floats, gradient: Floats, free: Flags) -> Flags:
    """Return which openings can move: not those that are pushed out over an end."""
    return free & ~((x <= 0) & (gradient > 0)) & ~((x >= 1) & (gradient < 0))


def make_plan(
    rooms: Sequence[PlannedRoom],
    sources: Mapping[str, PlannedSource],
    slot_hours: float,
    at_least: Sequence[Group] = (),
    at_most: Sequence[Group] = (),
    price_weight: float = 0.0,
    switch_weight: float = 0.0,
) -> dict[str, tuple[float, ...]]:
    """Plan the openings of all sources.

    Args:
        rooms: What the rooms ask for.
        sources: Every source the rooms are covered by, by id.
        slot_hours: The length of a slot in hours.
        at_least: Groups that should have at least their limit open.
        at_most: Groups that should have at most their limit open.
        price_weight: How much the price counts for when the heat is given.
        switch_weight: The cost of a relay that switches, and what the moves of the valves
            are weighed by.

    Returns:
        The opening in each slot by source id, as far ahead as the longest planned room of
        the source. A relay is 0 or 1 unless it is fixed on something else.

    Raises:
        ValueError: If a room is covered by a source that is not in ``sources``, or a number
            is not finite.
    """
    hours = between("slot_hours", slot_hours, 1e-6)
    column = {id_: index for index, id_ in enumerate(sources)}
    counts = dict.fromkeys(sources, 0)
    for room in rooms:
        for id_ in room.coverage:
            if id_ not in column:
                raise ValueError(f"the source {id_!r} of a room is not known")
            counts[id_] = max(counts[id_], len(room.costs))
    slots = max(counts.values(), default=0)
    if not slots:
        return {id_: () for id_ in sources}

    problem = _Problem(len(sources), slots, hours)
    for room in rooms:
        problem.add_room(room, sources, column, price_weight)
    table = np.zeros(problem.shape)
    free = np.zeros(problem.shape, np.bool_)
    for id_, source in sources.items():
        row = column[id_]
        if source.fixed is not None:
            table[row] = source.fixed
        else:
            free[row, : counts[id_]] = True
            if not source.on_off:
                problem.add_moves(
                    row, source.before, counts[id_], _GLIDE * switch_weight
                )
    for groups, sign in ((at_least, 1.0), (at_most, -1.0)):
        for group in groups:
            members = [column[id_] for id_ in group.sources if id_ in column]
            problem.add_group(members, group.limit, sign * group.weight)
    problem.finish()

    relays = [column[id_] for id_, item in sources.items() if item.on_off]
    before = np.array([source.before for source in sources.values()])
    for slot in range(slots):
        x = problem.fulfil(table.reshape(-1), free.reshape(-1))
        table = x.reshape(problem.shape).copy()
        chosen = np.array([row for row in relays if free[row, slot]], np.intp)
        if chosen.size:
            table[chosen, slot] = problem.settle(
                x, free.reshape(-1), slot, chosen, before[chosen], switch_weight
            )
            free[chosen, slot] = False
            if slot == 0:
                x = problem.improve(
                    table.reshape(-1),
                    free.reshape(-1),
                    chosen * slots,
                    before[chosen],
                    switch_weight,
                )
                table = x.reshape(problem.shape).copy()
        free[:, slot] = False
        before = table[:, slot]
    return {
        id_: tuple(float(value) for value in table[column[id_], : counts[id_]])
        for id_ in sources
    }


def main() -> None:
    """Showcase a room that is planned around an expensive hour."""
    dear_first = [1.0] * 4 + [0.0] * 4
    room = PlannedRoom(
        wish=0.5,
        coverage={"relay_1": 0.5, "relay_2": 0.5},
        costs=dear_first,
        evenness=0.05,
    )
    sources = {
        "relay_1": PlannedSource(on_off=True),
        "relay_2": PlannedSource(on_off=True),
    }
    slot_hours = 0.25
    switch_weight = 0.01

    for price_weight in (0.0, 2.0):
        plan = make_plan(
            [room],
            sources,
            slot_hours,
            price_weight=price_weight,
            switch_weight=switch_weight,
        )
        print(f"price weight {price_weight}:")
        for id_, openings in plan.items():
            print(f"  {id_}: {' '.join('#' if on else '.' for on in openings)}")


if __name__ == "__main__":
    main()
