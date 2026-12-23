import pytest

from heatingsystem import Blocking, CircuitPump, Relief, ReliefPhase, SleepLock


def relief_step(
    relief: Relief,
    needed: bool | None,
    seconds: float,
    valves: dict[str, float] | None = None,
    rearm: bool = True,
) -> set[str]:
    valves = {"east": 0.3, "west": 0.1} if valves is None else valves
    return set(relief.update(needed, valves, seconds, 10.0, 120.0, 60.0, rearm))


def test_relief_waits_opens_and_goes_back_one_valve_at_a_time() -> None:
    relief = Relief()

    assert relief_step(relief, True, 5) == set()
    assert relief_step(relief, True, 5) == set()
    assert relief_step(relief, True, 5) == {"east", "west"}
    assert relief_step(relief, True, 119) == {"east", "west"}
    assert relief_step(relief, True, 1) == {"east"}
    assert relief_step(relief, True, 59) == {"east"}
    assert relief_step(relief, True, 1) == set()
    assert relief.phase is ReliefPhase.IDLE


def test_relief_does_not_start_on_a_short_need() -> None:
    relief = Relief()

    relief_step(relief, True, 5)
    relief_step(relief, True, 9)
    relief_step(relief, False, 5)

    assert relief_step(relief, True, 5) == set()


def test_relief_ends_when_a_relay_takes_the_heat() -> None:
    relief = Relief()
    relief_step(relief, True, 0)
    relief_step(relief, True, 10)

    assert relief_step(relief, False, 5) == {"east"}


@pytest.mark.parametrize(("rearm", "opens_again"), [(True, False), (False, True)])
def test_a_new_relief_needs_the_need_to_have_been_gone(
    rearm: bool, opens_again: bool
) -> None:
    relief = Relief()
    for seconds in (0, 10, 120, 60, 10, 10):
        held = relief_step(relief, True, seconds, rearm=rearm)

    assert bool(held) is opens_again


def test_an_unknown_need_neither_starts_nor_ends_a_relief() -> None:
    relief = Relief()
    relief_step(relief, True, 0)
    assert relief_step(relief, None, 10) == set()

    relief_step(relief, True, 0)
    relief_step(relief, True, 10)
    assert relief_step(relief, None, 10) == {"east", "west"}


def test_blocking_follows_the_pump_with_a_delay_both_ways() -> None:
    blocking = Blocking()

    def step(pump_on: bool | None, seconds: float, online: bool = True) -> bool:
        return blocking.update(pump_on, online, seconds, 120.0, 5.0)

    assert step(False, 115) is False
    assert step(None, 100) is False
    assert step(False, 5) is True
    assert step(True, 4) is True
    assert step(True, 1) is False


def test_blocking_lets_go_when_the_producer_is_offline() -> None:
    blocking = Blocking()
    blocking.update(False, True, 200, 120.0, 5.0)
    blocking.update(False, True, 200, 120.0, 5.0)
    assert blocking.blocked

    assert blocking.update(False, False, 5, 120.0, 5.0) is False


def test_circuit_pump_starts_and_stops_with_a_delay() -> None:
    pump = CircuitPump()

    def step(sources: list[bool | None], seconds: float) -> bool | None:
        return pump.update(sources, False, seconds, 180.0, 60.0)

    assert step([False, False], 5) is False
    assert step([True, False], 100) is False
    assert step([True, None], 80) is True
    assert step([False, False], 59) is True
    assert step([True, False], 5) is True
    assert step([False, False], 59) is True
    assert step([False, False], 1) is False


def test_circuit_pump_stops_at_once_when_no_source_can_be_reached() -> None:
    pump = CircuitPump()
    pump.update([True], True, 5, 180.0, 60.0)

    assert pump.update([None, None], True, 5, 180.0, 60.0) is False


def test_sleep_lock_corrects_at_most_once_an_hour() -> None:
    lock = SleepLock()
    lock.lock(0.4, setpoint=21.0)

    assert lock.may_correct(error=1.0, band=1.5, hours=0.25, rest=1.0) is False
    assert lock.may_correct(error=2.0, band=1.5, hours=0.25, rest=1.0) is True
    lock.correct(0.6)
    waits = [lock.may_correct(2.0, 1.5, 0.25, 1.0) for _ in range(4)]

    assert waits == [False, False, False, True]
    assert lock.opening == 0.6
