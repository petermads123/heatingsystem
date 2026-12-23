"""Tests for the actuator mapping (heatingsystem.modulator)."""

import math

import pytest

import heatingsystem as hs
from heatingsystem.modulator.modulator import Modulator


def test_radiator_passes_the_demand_through() -> None:
    m = Modulator()
    assert [m.command(level) for level in (0.0, 0.37, 1.0)] == [0.0, 0.37, 1.0]
    assert m.history == (0.0, 0.37, 1.0)


def test_floor_heating_spreads_a_quarter_demand_over_the_window() -> None:
    m = Modulator("floor_heating")
    assert m.history_length == 24
    commands = [m.command(0.25) for _ in range(24)]
    # On whenever the duty so far is below 1/4; a tie rests the slot.
    on = [slot for slot, command in enumerate(commands, start=1) if command == 1.0]
    assert on == [1, 6, 10, 14, 18, 22]
    assert m.duty_cycle == 0.25


@pytest.mark.parametrize("level", [0.0, 1.0])
def test_floor_heating_is_constant_at_no_and_full_demand(level: float) -> None:
    m = Modulator("floor_heating", history_length=4)
    assert [m.command(level) for _ in range(10)] == [level] * 10


def test_floor_heating_reads_the_window_before_adding_its_own_command() -> None:
    m = Modulator("floor_heating", history_length=1)
    assert [m.command(0.5) for _ in range(4)] == [1.0, 0.0, 1.0, 0.0]


def test_window_keeps_the_newest_commands() -> None:
    m = Modulator(history_length=3)
    assert m.history == ()
    assert m.duty_cycle == 0.0
    for level in (0.1, 0.2):
        m.command(level)
    assert not m.is_history_full
    for level in (0.3, 0.4):
        m.command(level)
    assert m.is_history_full
    assert m.history == (0.2, 0.3, 0.4)
    assert m.duty_cycle == pytest.approx(0.3)


def test_hold_replaces_the_demand_until_released() -> None:
    m = Modulator(fixed_output=0.2)
    assert m.command(0.9) == 0.2
    m.fixed_output = None
    assert m.command(0.9) == 0.9
    assert m.history == (0.2, 0.9)


def test_hold_in_floor_heating_is_modulated_like_a_demand() -> None:
    held = Modulator("floor_heating", fixed_output=0.3)
    driven = Modulator("floor_heating")
    assert [held.command(1.0) for _ in range(30)] == [
        driven.command(0.3) for _ in range(30)
    ]


def test_mode_switch_takes_effect_on_the_next_command() -> None:
    m = Modulator("radiator")
    assert m.command(0.6) == 0.6
    m.mode = hs.HeatingMode.FLOOR_HEATING
    assert m.command(0.5) == 0.0  # the window already averages 0.6
    m.mode = "radiator"
    assert m.command(0.5) == 0.5


@pytest.mark.parametrize("bad", [-0.01, 1.01, math.nan])
def test_a_refused_demand_is_not_recorded_even_while_held(bad: float) -> None:
    m = Modulator(fixed_output=0.5)
    with pytest.raises(ValueError, match="^level "):
        m.command(bad)
    assert m.history == ()


def test_a_refused_setting_keeps_the_previous_one() -> None:
    m = Modulator("floor_heating", fixed_output=0.5)
    with pytest.raises(ValueError, match="mode must be .*'radiator', 'floor_heating'"):
        m.mode = "boiler"
    with pytest.raises(ValueError, match="^fixed_output "):
        m.fixed_output = 1.5
    assert m.mode is hs.HeatingMode.FLOOR_HEATING
    assert m.fixed_output == 0.5


def test_reset_clears_only_the_window() -> None:
    m = Modulator("floor_heating", history_length=5, fixed_output=1.0)
    m.command(0.0)
    m.reset()
    assert m.history == ()
    assert (m.mode, m.history_length, m.fixed_output) == ("floor_heating", 5, 1.0)
