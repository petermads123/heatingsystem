"""Tests for the PI controller (heatingsystem.pi_controller)."""

import json

import pytest

import heatingsystem as hs
from heatingsystem.pi_controller.pi_controller import PIController


def state(ctrl: PIController) -> tuple[object, ...]:
    """Everything a failed call must leave alone."""
    return (
        ctrl.to_dict(),
        ctrl.pi_output,
        ctrl.error,
        ctrl.p_term,
        ctrl.i_term,
    )


# --- The control law ---------------------------------------------------------


def test_steps_match_the_hand_calculation() -> None:
    ctrl = PIController(kp=0.3, ki=0.015, setpoint=21.0)

    # Error 1.5: 0.3 * 1.5 + 0.015 * 1.5.
    assert ctrl.update(19.5) == pytest.approx(0.4725)
    assert ctrl.integral == pytest.approx(1.5)

    # Error 1.0, integral 2.5: 0.3 + 0.0375.
    assert ctrl.update(20.0) == pytest.approx(0.3375)
    assert ctrl.integral == pytest.approx(2.5)
    assert ctrl.pi_output == pytest.approx(0.3375)

    # Error -0.5: -0.15 + 0.015 * 2.0 is below 0, so the valve closes. The integral
    # is held at 2.5, and i_term shows the 2.0 that the raw sum used.
    assert ctrl.update(21.5) == 0.0
    assert ctrl.integral == pytest.approx(2.5)
    assert ctrl.error == pytest.approx(-0.5)
    assert ctrl.p_term == pytest.approx(-0.15)
    assert ctrl.i_term == pytest.approx(0.03)


@pytest.mark.parametrize(
    ("integral", "measured", "bound"),
    [
        (0.0, 11.0, 1.0),
        (0.0, 31.0, 0.0),
        (20.0, 20.5, 1.0),  # a small error counts as well
        (-20.0, 21.5, 0.0),
        (4.5, 20.5, 1.0),  # 0.5 + 0.1 * 5.0 is exactly at the limit: saturated
    ],
)
def test_integral_holds_while_the_error_pushes_into_saturation(
    integral: float, measured: float, bound: float
) -> None:
    ctrl = PIController(kp=1.0, ki=0.1, setpoint=21.0)
    ctrl.integral = integral
    assert ctrl.update(measured) == bound
    assert ctrl.integral == integral


@pytest.mark.parametrize(
    ("integral", "measured", "bound", "after"),
    [(100.0, 22.0, 1.0, 99.0), (-100.0, 20.0, 0.0, -99.0)],
)
def test_integral_unwinds_while_the_error_pulls_out_of_saturation(
    integral: float, measured: float, bound: float, after: float
) -> None:
    ctrl = PIController(kp=1.0, ki=0.1, setpoint=21.0)
    ctrl.integral = integral
    assert ctrl.update(measured) == bound
    assert ctrl.integral == after


def test_an_overflowing_sum_closes_the_valve_and_holds_the_integral() -> None:
    ctrl = PIController(kp=1e308, ki=0.1, setpoint=21.0)
    assert ctrl.update(-1e308) == 0.0
    assert ctrl.pi_output == 0.0
    assert ctrl.integral == 0.0


def test_a_setpoint_passed_with_the_measurement_is_kept() -> None:
    ctrl = PIController(kp=0.1, ki=0.0, setpoint=21.0)
    assert ctrl.update(20.0, setpoint=22.0) == pytest.approx(0.2)
    assert ctrl.setpoint == 22.0
    assert ctrl.update(20.0) == pytest.approx(0.2)


def test_new_gains_apply_from_the_next_step() -> None:
    ctrl = PIController(kp=0.1, ki=0.0, setpoint=21.0)
    ctrl.update(20.0)
    ctrl.kp = 0.2
    ctrl.ki = 0.05
    assert ctrl.p_term == pytest.approx(0.1)  # still the last step's
    assert ctrl.update(20.0) == pytest.approx(0.2 + 0.05 * 2.0)


# --- Floor heating and the fixed output --------------------------------------


def test_floor_heating_duty_cycle_converges_to_the_demand() -> None:
    ctrl = PIController(kp=0.25, ki=0.0, mode="floor_heating", setpoint=21.0)
    commands = {ctrl.update(20.0) for _ in range(48)}
    assert commands == {0.0, 1.0}
    assert ctrl.pi_output == 0.25
    assert ctrl.duty_cycle == pytest.approx(0.25, abs=1 / 24)


@pytest.mark.parametrize("mode", ["radiator", "floor_heating"])
def test_the_pi_loop_keeps_running_under_a_fixed_output(mode: str) -> None:
    held = PIController(kp=0.3, ki=0.05, mode=mode, fixed_output=0.0)
    free = PIController(kp=0.3, ki=0.05, mode=mode)
    for measured in (20.0, 19.0, 15.0, 22.0, 20.5):
        assert held.update(measured) == 0.0
        free.update(measured)
        assert (held.integral, held.pi_output) == (free.integral, free.pi_output)

    held.fixed_output = None
    held.update(20.0)
    free.update(20.0)
    assert held.pi_output == free.pi_output


# --- Settings, failures and reset --------------------------------------------


@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("kp", float("nan")),
        ("ki", float("inf")),
        ("setpoint", float("nan")),
        ("fixed_output", 1.5),
        ("mode", "boiler"),
    ],
)
def test_a_bad_setting_is_refused_at_construction_and_later(
    name: str, bad: object
) -> None:
    with pytest.raises(ValueError, match=f"^{name} "):
        PIController(**{name: bad})  # type: ignore[arg-type]  # refused at runtime
    ctrl = PIController()
    before = state(ctrl)
    with pytest.raises(ValueError, match=f"^{name} "):
        setattr(ctrl, name, bad)
    assert state(ctrl) == before


def test_a_refused_measurement_changes_nothing() -> None:
    ctrl = PIController()
    ctrl.update(20.0)
    before = state(ctrl)
    with pytest.raises(ValueError, match="^measured "):
        ctrl.update(float("nan"), setpoint=25.0)
    with pytest.raises(TypeError, match="^measured "):
        ctrl.update("unavailable")  # type: ignore[arg-type]  # refused at runtime
    with pytest.raises(ValueError, match="^setpoint "):
        ctrl.update(20.0, setpoint=float("nan"))
    assert state(ctrl) == before


def test_a_failing_modulator_leaves_the_loop_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctrl = PIController()
    ctrl.update(20.0)
    before = state(ctrl)

    def fail(_self: hs.Modulator, _level: float) -> float:
        raise RuntimeError("actuator")

    monkeypatch.setattr(hs.Modulator, "command", fail)
    with pytest.raises(RuntimeError, match="actuator"):
        ctrl.update(18.0)
    assert state(ctrl) == before


def test_reset_clears_the_running_state_and_keeps_the_settings() -> None:
    settings = {"kp": 0.5, "ki": 0.02, "setpoint": 20.0, "history_length": 6}
    ctrl = PIController(**settings, mode="floor_heating", fixed_output=0.5)  # type: ignore[arg-type]  # history_length is an int
    fresh = PIController(**settings, mode="floor_heating", fixed_output=0.5)  # type: ignore[arg-type]  # history_length is an int
    assert ctrl.pi_output is None
    ctrl.update(19.0)
    assert state(ctrl) != state(fresh)
    ctrl.reset()
    assert state(ctrl) == state(fresh)


# --- Snapshot ----------------------------------------------------------------


def test_snapshot_format_is_stable() -> None:
    # Callers store this: a changed key or type breaks their saved snapshots.
    ctrl = PIController(history_length=3, fixed_output=0.5)
    ctrl.update(20.0)
    assert json.dumps(ctrl.to_dict()) == (
        '{"kp": 0.3, "ki": 0.015, "setpoint": 21.0, "mode": "radiator", '
        '"history_length": 3, "fixed_output": 0.5, "integral": 1.0, '
        '"history": [0.5]}'
    )


def test_a_restored_controller_continues_like_the_original() -> None:
    original = PIController(0.3, 0.05, "floor_heating", 20.5, history_length=6)
    for measured in (19.0, 20.0, 20.4, 18.0):
        original.update(measured)
    original.fixed_output = 0.5
    original.update(20.0)

    restored = PIController.from_dict(json.loads(json.dumps(original.to_dict())))
    assert restored.to_dict() == original.to_dict()
    assert (restored.pi_output, restored.error) == (None, None)

    for ctrl in (original, restored):
        ctrl.fixed_output = None
    readings = [19.5, 20.0, 20.6, 20.2, 19.9, 20.4] * 3
    assert [restored.update(t) for t in readings] == [
        original.update(t) for t in readings
    ]


@pytest.mark.parametrize(
    ("change", "error", "message"),
    [
        ({"kp": "0.3"}, TypeError, "^kp "),
        ({"integral": float("nan")}, ValueError, "^integral "),
        ({"mode": "boiler"}, ValueError, "^mode "),
        ({"history_length": 0}, ValueError, "^history_length "),
        ({"fixed_output": 2.0}, ValueError, "^fixed_output "),
        ({"history": [0.0, 1.5]}, ValueError, r"^history\[1\] "),
        ({"history": "01"}, TypeError, "^history "),
        ({"history": [0.0] * 25}, ValueError, "history has 25 entries"),
        ({"saved_at": 0}, ValueError, "saved_at"),
    ],
)
def test_from_dict_refuses_a_bad_snapshot_naming_the_key(
    change: dict[str, object], error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        PIController.from_dict({**PIController().to_dict(), **change})
