import pytest

from heatingsystem import Demand, Group, allocate, heat_from


def test_shared_relay_opens_at_the_average_weighted_by_priority() -> None:
    demands = [Demand(0.6, {"r": 1.0}, 1.0), Demand(0.2, {"r": 1.0}, 0.7)]

    # The average of 0.6 and 0.2 with the weights 1 and 0.7.
    assert allocate(demands)["r"] == pytest.approx(0.4353, abs=1e-3)


def test_rooms_get_their_wish_when_the_sources_allow_it() -> None:
    # B alone decides r2 (20 %), so r1 must give A the rest: 0.5 * 1 + 0.5 * 0.2 = 0.6.
    demands = [Demand(0.6, {"r1": 0.5, "r2": 0.5}), Demand(0.2, {"r2": 1.0})]

    openings = allocate(demands)

    assert openings["r1"] == pytest.approx(1.0, abs=1e-3)
    assert openings["r2"] == pytest.approx(0.2, abs=1e-3)


def test_evenness_pulls_a_rooms_sources_together() -> None:
    demands = [
        Demand(0.6, {"r1": 0.5, "r2": 0.5}, evenness=0.1),
        Demand(0.2, {"r2": 1.0}),
    ]

    openings = allocate(demands)

    assert openings["r1"] == pytest.approx(0.83, abs=5e-3)
    assert openings["r2"] == pytest.approx(0.26, abs=5e-3)


def test_too_few_open_relays_press_every_relay_up() -> None:
    demands = [Demand(0.1, {f"r{n}": 1.0}) for n in range(3)]
    group = Group(("r0", "r1", "r2"), limit=1, weight=0.5)

    # The derivative is zero where u is (0.1 + 0.5) / (1 + 0.5 * 3).
    assert list(allocate(demands, at_least=[group]).values()) == pytest.approx(
        [0.24] * 3, abs=1e-3
    )


def test_too_many_open_relays_press_every_relay_down() -> None:
    demands = [Demand(0.6, {f"r{n}": 1.0}) for n in range(4)]
    group = Group(("r0", "r1", "r2", "r3"), limit=2, weight=0.5)

    # The derivative is zero where u is (0.6 + 0.5 * 2) / (1 + 0.5 * 4).
    assert list(allocate(demands, at_most=[group]).values()) == pytest.approx(
        [0.5333] * 4, abs=1e-3
    )


def test_limits_do_nothing_while_they_are_met() -> None:
    demands = [Demand(0.6, {"r1": 1.0}), Demand(0.7, {"r2": 1.0})]
    both = ("r1", "r2")

    openings = allocate(
        demands,
        at_least=[Group(both, limit=1, weight=0.5)],
        at_most=[Group(both, limit=2, weight=0.5)],
    )

    assert openings == pytest.approx({"r1": 0.6, "r2": 0.7}, abs=1e-3)


def test_a_fixed_source_is_made_up_for_by_the_others() -> None:
    demand = Demand(0.5, {"r1": 0.5, "r2": 0.5})

    openings = allocate([demand], fixed={"r1": 1.0})

    assert openings == pytest.approx({"r1": 1.0, "r2": 0.0}, abs=1e-3)


def test_heat_counts_only_what_covers_the_room() -> None:
    # Covered by 0.8 in total: (0.6 * 1 + 0.2 * 0) / 0.8
    assert heat_from({"r1": 0.6, "r2": 0.2}, {"r1": 1.0}) == pytest.approx(0.75)
