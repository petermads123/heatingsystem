"""The number checks shared by the package."""

import math


def finite(name: str, value: float) -> float:
    """Return ``value`` as a float, or raise when it is not a finite number.

    Args:
        name: What the value is, for the error message.
        value: The value to check.

    Returns:
        The value as a float.

    Raises:
        TypeError: If ``value`` is not a number.
        ValueError: If ``value`` is infinite or not a number.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value}")
    return float(value)


def between(name: str, value: float, low: float, high: float = math.inf) -> float:
    """Return ``value`` as a float, or raise when it is outside ``low`` to ``high``.

    Args:
        name: What the value is, for the error message.
        value: The value to check.
        low: The lowest value allowed.
        high: The highest value allowed.

    Returns:
        The value as a float.

    Raises:
        TypeError: If ``value`` is not a number.
        ValueError: If ``value`` is not finite or is outside the range.
    """
    number = finite(name, value)
    if not low <= number <= high:
        raise ValueError(f"{name} must be from {low} to {high}, got {value}")
    return number


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    """Return ``value`` moved to the nearest end when it is outside the range.

    Args:
        value: The value to hold inside the range.
        low: The lowest value returned.
        high: The highest value returned.

    Returns:
        The value, at least ``low`` and at most ``high``.
    """
    return max(low, min(high, value))


def main() -> None:
    """Showcase the checks."""
    opening = 0.4
    too_open = 1.7

    checked = between("opening", opening, 0.0, 1.0)
    held = clamp(too_open)

    print(f"checked: {checked}")
    print(f"held inside 0 to 1: {held}")


if __name__ == "__main__":
    main()
