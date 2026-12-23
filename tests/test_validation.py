"""Tests for the shared numeric contract (heatingsystem._validation)."""

import math
import sys
from fractions import Fraction

import pytest

from heatingsystem import _validation


def test_finite_returns_a_float_and_normalises_negative_zero() -> None:
    assert _validation.finite("x", Fraction(1, 4)) == 0.25
    assert isinstance(_validation.finite("x", 3), float)
    assert math.copysign(1.0, _validation.finite("x", -0.0)) == 1.0


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        ("1.0", TypeError),
        (True, TypeError),
        (math.nan, ValueError),
        (math.inf, ValueError),
        (10**400, OverflowError),
    ],
)
def test_finite_refuses_what_is_not_a_finite_real_number(
    bad: object, error: type[Exception]
) -> None:
    with pytest.raises(error, match="^kp "):
        _validation.finite("kp", bad)


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        (2.0, TypeError),
        (True, TypeError),
        (0, ValueError),
        (sys.maxsize + 1, OverflowError),
    ],
)
def test_window_length_is_a_positive_int(bad: object, error: type[Exception]) -> None:
    assert _validation.window_length(1) == 1
    with pytest.raises(error, match="^history_length "):
        _validation.window_length(bad)


def test_level_includes_its_bounds_and_repeats_the_callers_value() -> None:
    assert _validation.level("x", 0, 0.0, 1.0) == 0.0
    assert _validation.level("x", 1, 0.0, 1.0) == 1.0
    with pytest.raises(ValueError, match=r"x must be in \[0.0, 1.0\], got -0.1"):
        _validation.level("x", -0.1, 0.0, 1.0)
    with pytest.raises(ValueError, match=r"got Fraction\(3, 2\)"):
        _validation.level("x", Fraction(3, 2), 0.0, 1.0)


def test_snapshot_mapping_wants_exactly_the_keys() -> None:
    keys = frozenset({"a", "b"})
    good = {"a": 1, "b": 2}
    assert _validation.snapshot_mapping(good, keys) is good
    with pytest.raises(ValueError, match=r"missing.*'b'"):
        _validation.snapshot_mapping({"a": 1, "c": 3}, keys)  # missing named first
    with pytest.raises(ValueError, match=r"unknown.*'c'"):
        _validation.snapshot_mapping({**good, "c": 3}, keys)
    with pytest.raises(TypeError, match="str"):
        _validation.snapshot_mapping('{"a": 1}', keys)


def test_snapshot_mapping_names_unknown_keys_that_cannot_be_sorted() -> None:
    # Fixed bug: sorting mixed key types raised a bare TypeError.
    with pytest.raises(ValueError, match="unknown"):
        _validation.snapshot_mapping({"a": 1, "z": 2, 7: 3}, frozenset({"a"}))
