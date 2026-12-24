import pytest

from heatingsystem import LookBack


def test_look_back_forgets_what_is_older_than_the_window() -> None:
    look = LookBack(hours=2.0)
    look.record(2.0, 2.0)
    look.record(0.5, 0.0)

    # The window now holds 1.5 hours open and 0.5 closed.
    assert look.share == pytest.approx(0.75)


def test_a_shorter_window_keeps_the_newest_part() -> None:
    look = LookBack(hours=4.0)
    look.record(2.0, 0.0)
    look.record(1.0, 1.0)

    look.resize(2.0)

    assert look.share == pytest.approx(0.5)


def test_a_window_of_nothing_remembers_nothing() -> None:
    look = LookBack(hours=0.0)
    look.record(1.0, 1.0)

    assert (look.covered, look.share) == (0.0, None)
