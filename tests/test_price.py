import pytest

from heatingsystem import heat_costs


def test_a_slot_costs_what_it_is_dearer_than_the_cheapest() -> None:
    # The average is 2, so 3 costs (3 - 1) / 2 and 2 costs (2 - 1) / 2.
    assert heat_costs([3.0, 2.0, 1.0], 1.0, (1.0,), 3, 1.0) == pytest.approx(
        (1.0, 0.5, 0.0)
    )


def test_heat_also_uses_power_in_the_slot_after() -> None:
    # The prices of heat are 2, 1 and 1, with the average 4 / 3.
    costs = heat_costs([3.0, 1.0, 1.0, 1.0], 1.0, (0.5, 0.5), 3, 1.0)

    assert costs == pytest.approx((0.75, 0.0, 0.0))


def test_hourly_prices_are_spread_over_quarters() -> None:
    assert heat_costs([3.0, 1.0], 1.0, (1.0,), 8, 0.25) == pytest.approx(
        [1.0] * 4 + [0.0] * 4
    )


@pytest.mark.parametrize("prices", [[], [2.0], [2.0] * 40, [0.0] * 40])
def test_prices_that_say_nothing_change_nothing(prices: list[float]) -> None:
    assert heat_costs(prices, 0.25, (0.5, 0.5), 32, 0.25) == (0.0,) * 32


def test_a_slot_without_a_price_costs_the_average() -> None:
    assert heat_costs([3.0, 1.0], 1.0, (1.0,), 4, 1.0) == pytest.approx(
        (1.0, 0.0, 0.5, 0.5)
    )


def test_prices_below_zero_give_no_reward_for_heat() -> None:
    assert min(heat_costs([-1.0, 1.0], 1.0, (1.0,), 2, 1.0)) == 0.0
