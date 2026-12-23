import pytest

from heatingsystem import LookBack, choose_relays

STEP = 0.25


def run(
    openings: dict[str, float],
    rooms: list[dict[str, float]],
    steps: int,
    window: float = 8.0,
) -> list[dict[str, bool]]:
    looks = {id_: LookBack(window) for id_ in openings}
    history = []
    for _ in range(steps):
        owed = {id_: looks[id_].owed(openings[id_], STEP) for id_ in openings}
        on = choose_relays(owed, rooms, [list(openings)], 4.0, 1.0)
        for id_, is_on in on.items():
            looks[id_].record(STEP, STEP if is_on else 0.0)
        history.append(on)
    return history


def test_two_relays_in_a_room_take_turns_at_half_open() -> None:
    room = {"r1": 0.5, "r2": 0.5}

    history = run({"r1": 0.5, "r2": 0.5}, [room], steps=32)

    assert all(sum(step.values()) == 1 for step in history)
    assert sum(step["r1"] for step in history) == 16


def test_relays_overlap_when_the_room_needs_more_than_one() -> None:
    room = {"r1": 0.5, "r2": 0.5}

    history = run({"r1": 0.75, "r2": 0.75}, [room], steps=32)

    assert {sum(step.values()) for step in history} == {1, 2}


def test_relays_are_on_the_share_of_the_time_their_opening_says() -> None:
    openings = {"r1": 0.1, "r2": 0.35, "r3": 0.8}
    rooms = [{"r1": 0.5, "r2": 0.5}, {"r2": 0.3, "r3": 0.7}]

    history = run(openings, rooms, steps=320)

    for id_, opening in openings.items():
        share = sum(step[id_] for step in history) / len(history)
        assert share == pytest.approx(opening, abs=0.03)


def test_fully_open_and_closed_relays_never_switch() -> None:
    history = run({"r1": 1.0, "r2": 0.0}, [{"r1": 0.5, "r2": 0.5}], steps=40)

    assert all(step == {"r1": True, "r2": False} for step in history)


def test_look_back_forgets_what_is_older_than_the_window() -> None:
    look = LookBack(hours=2.0)
    look.record(2.0, 2.0)
    look.record(0.5, 0.0)

    # The window now holds 1.5 hours on and 0.5 off.
    assert look.share == pytest.approx(0.75)


def test_a_shorter_window_keeps_the_newest_part() -> None:
    look = LookBack(hours=4.0)
    look.record(2.0, 0.0)
    look.record(1.0, 1.0)

    look.resize(2.0)

    assert look.share == pytest.approx(0.5)
