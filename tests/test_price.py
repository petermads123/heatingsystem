import pytest

from heatingsystem import PriceAccount, price_ratio


def test_the_ratio_compares_now_with_the_average_ahead() -> None:
    prices = [1.0, 2.0, 3.0, 2.0]

    # Average 2.0; the price now is half of it.
    assert price_ratio(prices, 1.0, (1.0,), hours_ahead=4) == pytest.approx(0.5)


def test_heat_started_now_also_costs_the_next_slot() -> None:
    prices = [1.0, 3.0, 3.0, 3.0, 3.0]

    # Cost of heat: 2, 3, 3, 3; average 2.75.
    assert price_ratio(prices, 1.0, (0.5, 0.5), hours_ahead=4) == pytest.approx(
        2 / 2.75
    )


@pytest.mark.parametrize(
    ("slots", "hours_ahead", "known"),
    [(7, 8, False), (8, 8, True), (4, 1, True), (3, 1, False)],
)
def test_a_short_forecast_gives_no_ratio(
    slots: int, hours_ahead: float, known: bool
) -> None:
    ratio = price_ratio([1.0] * slots, 0.25, (1.0,), hours_ahead)

    assert (ratio is not None) is known


def test_cheap_heat_is_taken_and_dear_heat_put_off() -> None:
    account = PriceAccount()

    cheap = account.shift(0.5, 0.8, 1.0, 8.0, error=0.0, band=0.5)
    dear = account.shift(0.5, 1.2, 1.0, 8.0, error=0.0, band=0.5)

    assert cheap == pytest.approx(0.7)
    assert dear == pytest.approx(0.3)


def test_the_price_moves_nothing_at_the_edge_of_the_comfort_band() -> None:
    account = PriceAccount()

    # 0.5 °C too cold: dear heat is not put off, but cheap heat is still taken.
    assert account.shift(0.5, 1.4, 1.0, 8.0, error=0.5, band=0.5) == 0.5
    assert account.shift(0.5, 0.8, 1.0, 8.0, error=0.5, band=0.5) > 0.5
    # Halfway to the edge the move is halved.
    assert account.shift(0.5, 1.4, 1.0, 8.0, error=0.25, band=0.5) == pytest.approx(0.3)


def test_heat_taken_ahead_is_paid_back() -> None:
    account = PriceAccount()
    account.settle(wish=0.2, shifted=0.6, hours=2.0)

    assert account.balance == pytest.approx(0.8)
    # At an average price the wish is 0.8 / 8 lower.
    assert account.shift(0.5, 1.0, 1.0, 8.0, error=0.0, band=0.5) == pytest.approx(0.4)


def test_nothing_moves_without_a_ratio_or_a_strength() -> None:
    account = PriceAccount()
    account.settle(wish=0.0, shifted=1.0, hours=1.0)

    assert account.shift(0.5, None, 1.0, 8.0, error=0.0, band=0.5) == 0.5
    assert account.shift(0.5, 0.5, 0.0, 8.0, error=0.0, band=0.5) == 0.5
