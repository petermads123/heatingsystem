import pytest

from heatingsystem import Group, PlannedRoom, PlannedSource, heat_from, make_plan

SLOT = 0.25
FLAT = [0.0] * 32


def relays(*ids: str, **changes: PlannedSource) -> dict[str, PlannedSource]:
    return {id_: PlannedSource(on_off=True) for id_ in ids} | changes


def hours(plan: tuple[float, ...]) -> float:
    return sum(plan) * SLOT


@pytest.mark.parametrize(
    ("had", "planned"),
    [
        (2.0, 1.2),  # 20 % of 16 hours is 3.2, and 2 of them are given
        (1.6, 1.6),
        (4.0, 0.0),  # more than its share already
    ],
)
def test_the_plan_gives_what_is_missing_of_the_wish(had: float, planned: float) -> None:
    room = PlannedRoom(0.2, {"r": 1.0}, FLAT, balance=had - 0.2 * 8)

    plan = make_plan([room], relays("r"), SLOT, switch_weight=0.01)

    # The ends of the plan fall somewhere in a turn, so it is not exact.
    assert hours(plan["r"]) == pytest.approx(planned, abs=0.51)
    assert set(plan["r"]) <= {0.0, 1.0}


@pytest.mark.parametrize("wish", [0.6, 1.0])
def test_a_cold_room_does_not_wait_when_every_hour_costs_the_same(wish: float) -> None:
    room = PlannedRoom(wish, {"r": 1.0}, FLAT)

    plan = make_plan([room], relays("r"), SLOT, price_weight=8.0, switch_weight=0.1)

    assert plan["r"][:4] == (1.0,) * 4


def test_heat_is_put_where_it_is_cheap() -> None:
    dear_first = [1.0] * 16 + [0.0] * 16
    room = PlannedRoom(0.5, {"r": 1.0}, dear_first)

    even = make_plan([room], relays("r"), SLOT, price_weight=0.0)
    moved = make_plan([room], relays("r"), SLOT, price_weight=8.0)

    assert hours(even["r"][:16]) == pytest.approx(2.0, abs=0.51)
    assert hours(moved["r"][:16]) < 1.0
    assert hours(moved["r"][16:]) > 2.5


@pytest.mark.parametrize("price_weight", [8.0, 50.0])
@pytest.mark.parametrize("on_off", [True, False])
def test_the_price_moves_heat_but_does_not_leave_it_out(
    price_weight: float, on_off: bool
) -> None:
    dearer_and_dearer = [slot / 12 for slot in range(12)]
    room = PlannedRoom(0.3, {"s": 1.0}, dearer_and_dearer, balance=0.1)

    plan = make_plan(
        [room], {"s": PlannedSource(on_off)}, SLOT, price_weight=price_weight
    )

    # 30 % of 3 hours, less the 0.1 it is ahead. A relay can only give whole slots.
    assert hours(plan["s"]) == pytest.approx(0.8, abs=0.13)


@pytest.mark.parametrize("price_weight", [8.0, 50.0])
def test_the_price_decides_when_and_not_how_much(price_weight: float) -> None:
    dearer_and_dearer = [slot / 12 for slot in range(12)]
    rooms = [
        PlannedRoom(0.3, {"valve": 1.0}, dearer_and_dearer, balance=0.1),
        PlannedRoom(0.3, {"relay": 1.0}, dearer_and_dearer, balance=0.15),
    ]
    sources = relays("relay", valve=PlannedSource(on_off=False))

    plan = make_plan(rooms, sources, SLOT, price_weight=price_weight)

    # 30 % of 3 hours, less what each room is ahead.
    assert hours(plan["valve"]) == pytest.approx(0.8, abs=0.01)
    assert hours(plan["relay"]) == 0.75


def test_a_room_that_misses_more_than_there_are_hours_for_gets_them_all() -> None:
    room = PlannedRoom(0.8, {"r": 1.0}, [1.0, 0.0] * 6, balance=-1.0)

    plan = make_plan([room], relays("r"), SLOT, price_weight=8.0)

    assert set(plan["r"]) == {1.0}


def test_a_room_that_wants_nothing_gets_nothing_however_cheap() -> None:
    room = PlannedRoom(0.0, {"r": 1.0}, FLAT)

    plan = make_plan([room], relays("r"), SLOT, price_weight=50.0)

    assert not any(plan["r"])


def test_the_relays_of_a_room_take_turns() -> None:
    room = PlannedRoom(0.5, {"r1": 0.5, "r2": 0.5}, FLAT, evenness=0.05)

    plan = make_plan([room], relays("r1", "r2"), SLOT, switch_weight=0.01)

    both = [first + second for first, second in zip(*plan.values(), strict=True)]
    assert both.count(1.0) >= 28
    assert hours(plan["r1"]) == pytest.approx(hours(plan["r2"]), abs=1.01)


def test_rooms_that_share_a_relay_meet_by_priority() -> None:
    def open_hours(priority: float) -> float:
        rooms = [
            PlannedRoom(0.8, {"r": 1.0}, FLAT, priority=1.0),
            PlannedRoom(0.2, {"r": 1.0}, FLAT, priority=priority),
        ]
        return hours(make_plan(rooms, relays("r"), SLOT)["r"])

    assert open_hours(1.0) == pytest.approx(0.5 * 8, abs=0.51)
    # The average of 0.8 and 0.2 with the weights 1 and 0.25.
    assert open_hours(0.25) == pytest.approx(0.68 * 8, abs=0.51)


def test_the_limits_press_relays_apart_and_together() -> None:
    ids = tuple(f"r{number}" for number in range(6))
    dear_first = [1.0] * 16 + [0.0] * 16
    rooms = [PlannedRoom(0.5, {id_: 1.0}, dear_first) for id_ in ids]

    def open_counts(weight: float) -> list[float]:
        at_least, at_most = Group(ids, 1, weight), Group(ids, 4, weight)
        plan = make_plan(
            rooms, relays(*ids), SLOT, [at_least], [at_most], price_weight=8.0
        )
        return [sum(slot) for slot in zip(*plan.values(), strict=True)]

    free, pressed = open_counts(0.0), open_counts(1.0)

    def outside(counts: list[float]) -> float:
        return sum(max(1 - count, 0, count - 4) for count in counts)

    assert outside(pressed) < outside(free) / 2


def test_a_known_opening_is_kept_and_made_up_for() -> None:
    room = PlannedRoom(0.5, {"r1": 0.5, "r2": 0.5}, FLAT)
    sources = relays("r2", r1=PlannedSource(on_off=True, fixed=1.0))

    plan = make_plan([room], sources, SLOT)

    assert set(plan["r1"]) == {1.0}
    assert not any(plan["r2"])


def test_a_valve_glides_towards_the_wish() -> None:
    room = PlannedRoom(0.4, {"v": 1.0}, [0.0] * 12)
    valve = {"v": PlannedSource(on_off=False, before=0.2)}

    plan = make_plan([room], valve, SLOT, switch_weight=0.1)["v"]

    moves = [now - before for before, now in zip((0.2, *plan), plan, strict=False)]
    assert 0.2 < plan[0] < plan[2]
    assert max(abs(move) for move in moves) < 0.1
    assert sum(plan) / len(plan) == pytest.approx(0.4, abs=0.02)


def test_heat_counts_only_what_covers_the_room() -> None:
    # Covered by 0.8 in total: (0.6 * 1 + 0.2 * 0) / 0.8
    assert heat_from({"r1": 0.6, "r2": 0.2}, {"r1": 1.0}) == pytest.approx(0.75)
