import pytest

from heatingsystem import PIController


def test_the_wish_is_the_proportional_plus_the_integral_term() -> None:
    controller = PIController(kp=0.2, ki=0.005, i_term=0.3)

    # 0.2 * 1 + 0.3 + 0.005 * 1 * 2
    assert controller.update(error=1.0, hours=2.0) == pytest.approx(0.51)


def test_the_step_length_does_not_change_the_integral_term() -> None:
    often, seldom = PIController(0.1, 0.01), PIController(0.1, 0.01)

    for _ in range(12):
        often.update(1.0, hours=0.25)
    seldom.update(1.0, hours=3.0)

    assert often.i_term == pytest.approx(seldom.i_term)


def test_the_integral_term_does_not_wind_up_past_full_heat() -> None:
    controller = PIController(kp=0.5, ki=0.1)

    for _ in range(50):
        assert controller.update(3.0, hours=1.0) == 1.0

    assert controller.i_term == 0.0


def test_a_lower_rate_slows_the_integral_term() -> None:
    controller = PIController(kp=0.0, ki=0.1)

    controller.update(1.0, hours=1.0, rate=0.25)

    assert controller.i_term == pytest.approx(0.025)


def test_a_failed_step_leaves_the_state() -> None:
    controller = PIController(kp=0.1, ki=0.1, i_term=0.2)

    with pytest.raises(ValueError, match="error must be finite"):
        controller.update(float("nan"), hours=1.0)

    assert controller.i_term == 0.2
