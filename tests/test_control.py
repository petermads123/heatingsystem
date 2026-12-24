import json
from dataclasses import replace
from typing import Any

import pytest

from heatingsystem import (
    Circuit,
    HeatingControl,
    HeatingType,
    House,
    Mode,
    ProducerReading,
    Reading,
    Reason,
    ReliefPhase,
    Role,
    Room,
    RoomReading,
    Source,
    SourceKind,
    SourceReading,
    control,
    planning,
)

FLOOR, RADIATOR = HeatingType.FLOOR, HeatingType.RADIATOR
STEP = 900.0
RUNNING = ProducerReading(online=True, heating=True, pump_on=True)
STILL = ProducerReading(online=True, heating=False, pump_on=False)

HOUSE = House(
    circuits=(
        Circuit("box", FLOOR, Role.TAKER, max_open=3, has_pump=True),
        Circuit("radiators", RADIATOR, Role.RELIEF),
    ),
    sources=(
        Source("r1", "box", SourceKind.ON_OFF),
        Source("r2", "box", SourceKind.ON_OFF),
        Source("east", "radiators", SourceKind.MODULATING),
        Source("west", "radiators", SourceKind.MODULATING),
        Source("thermostat", "radiators", SourceKind.THERMOSTAT),
    ),
    rooms=(
        Room("kitchen", FLOOR, {"r1": 0.5, "r2": 0.5}),
        Room("bedroom", RADIATOR, {"east": 0.5, "west": 0.5}, ki=0.02),
        Room("guest", RADIATOR, {"thermostat": 1.0}),
    ),
)


def look(
    kitchen: RoomReading | None = None,
    bedroom: RoomReading | None = None,
    producer: ProducerReading | None = RUNNING,
    pump: bool = True,
    **sources: SourceReading,
) -> Reading:
    default = {
        "r1": SourceReading(on=True),
        "r2": SourceReading(on=False),
        "east": SourceReading(position=0.0),
        "west": SourceReading(position=0.0),
    }
    return Reading(
        rooms={
            "kitchen": kitchen or RoomReading(21.0, 22.0),
            "bedroom": bedroom or RoomReading(20.0, 21.0),
            "guest": RoomReading(20.0, 19.0),
        },
        sources=default | sources,
        pumps={"box": pump},
        producer=producer,
    )


def test_a_step_gives_every_source_its_command() -> None:
    result = HeatingControl(HOUSE).update(look(), STEP, step=True)

    # kp * 1 °C + ki * 1 °C * 0.25 h
    assert result.rooms["bedroom"].wish == pytest.approx(0.205)
    # The valve starts to glide from 0 towards the wish.
    assert 0.0 < (result.sources["east"].value or 0.0) < 0.205
    assert result.sources["r1"].value in (0.0, 1.0)
    assert result.sources["thermostat"].value == 19.0
    assert {source.reason for source in result.sources.values()} == {Reason.AUTO}


def test_the_result_tells_what_was_given_and_what_is_planned() -> None:
    heating = HeatingControl(HOUSE)
    for _ in range(8):
        result = heating.update(look(), STEP, step=True)

    relay, room = result.sources["r1"], result.rooms["kitchen"]
    # One of the two relays has been on for two hours, which is half of the heat.
    assert room.delivered == pytest.approx(0.5)
    assert relay.share == 1.0
    assert (len(relay.plan), result.slot_hours) == (32, 0.25)
    assert relay.plan[0] == relay.value
    assert room.planned is not None
    assert (room.hours_back, room.hours_ahead) == (2, 8)
    assert room.reached == pytest.approx((0.5 * 2 + room.planned * 8) / 10)


def test_nothing_is_decided_between_the_steps() -> None:
    heating = HeatingControl(HOUSE)
    first = heating.update(look(), STEP, step=True)

    later = heating.update(look(kitchen=RoomReading(15.0, 25.0)), 5.0)

    assert later.sources == first.sources


def test_a_mode_wins_over_everything_a_source_is_told() -> None:
    result = HeatingControl(HOUSE).update(
        look(
            producer=STILL,
            r1=SourceReading(mode=Mode.FIXED, on=True),
            east=SourceReading(mode=Mode.FIXED, fixed=0.3),
            west=SourceReading(mode=Mode.CLOSED),
            thermostat=SourceReading(mode=Mode.CLOSED),
        ),
        STEP,
        step=True,
    )

    assert result.blocked
    assert result.sources["r1"].value == 1.0
    assert result.sources["r2"].value == 0.0
    assert result.sources["r2"].reason is Reason.BLOCKED
    assert result.sources["east"].value == 0.3
    assert result.sources["west"].value == 0.0
    assert result.sources["thermostat"].value == 7.0


def test_a_room_outside_the_control_looks_after_itself() -> None:
    out = RoomReading(20.0, 21.0, included=False)

    result = HeatingControl(HOUSE).update(look(out, out), STEP, step=True)

    assert result.sources["east"].value is None
    assert result.sources["r1"].value == 0.0
    assert result.rooms["bedroom"].wish is None


def test_a_room_without_a_temperature_is_let_go_after_three_steps() -> None:
    heating = HeatingControl(HOUSE)
    heating.update(look(), STEP, step=True)
    lost = look(RoomReading(None, 22.0), RoomReading(None, 21.0))

    results = [heating.update(lost, STEP, step=True) for _ in range(3)]

    assert results[1].sources["east"].value is not None
    assert results[2].sources["east"].value is None
    assert results[2].sources["r1"].value == 0.0
    assert results[2].rooms["kitchen"].reason is Reason.NO_MEASUREMENT


def test_a_still_producer_pauses_what_it_feeds() -> None:
    heating = HeatingControl(HOUSE)
    before = heating.update(look(), STEP, step=True)
    share = before.sources["r1"].share
    assert share == 1.0

    heating.update(look(producer=STILL), 5.0)
    heating.update(look(producer=STILL), 120.0)
    still = heating.update(look(producer=STILL, r1=SourceReading(on=False)), STEP, True)

    assert still.sources["r1"].reason is Reason.BLOCKED
    assert still.sources["thermostat"].value == 7.0
    assert still.sources["r1"].share == pytest.approx(share)
    # Only the 5 seconds before the blocking count, not the quarter of an hour in it.
    kitchen = still.rooms["kitchen"].i_term
    assert kitchen == pytest.approx(before.rooms["kitchen"].i_term, abs=1e-5)


def test_sleep_locks_the_valves_on_the_integral_term() -> None:
    heating = HeatingControl(HOUSE)
    for _ in range(20):
        heating.update(look(), STEP, step=True)
    asleep = RoomReading(20.0, 21.0, asleep=True)

    # 0.02 per °C per hour, 1 °C for 5 hours, a quarter speed while held off its wish.
    locked = heating.update(look(bedroom=asleep), 5.0)
    i_term = locked.rooms["bedroom"].i_term
    colder = replace(asleep, temperature=19.8, setpoint=25.0)
    later = heating.update(look(bedroom=colder), STEP, step=True)
    limited = heating.update(look(bedroom=replace(asleep, max_asleep=0.05)), 5.0)
    awake = heating.update(look(), 5.0)

    assert locked.sources["east"].value == round(i_term, 2) > 0
    assert later.sources["east"].value == locked.sources["east"].value
    assert later.rooms["bedroom"].i_term == i_term
    assert limited.sources["east"].value == 0.05
    assert awake.sources["east"].reason is Reason.AUTO


def test_a_sleeping_room_far_off_is_corrected_once_an_hour() -> None:
    heating = HeatingControl(HOUSE)
    cold = RoomReading(18.0, 21.0, asleep=True)
    heating.update(look(bedroom=cold), 5.0)

    values = [
        heating.update(look(bedroom=cold), STEP, step=True).rooms["bedroom"].i_term
        for _ in range(5)
    ]

    # One step of 0.02 * 3 °C * 0.25 h at once, and the next an hour later.
    assert values == pytest.approx([0.015, 0.015, 0.015, 0.015, 0.03], abs=1e-4)


def test_relief_opens_the_valves_when_no_relay_takes_the_heat() -> None:
    heating = HeatingControl(HOUSE)
    closed = SourceReading(on=False)
    heating.update(look(), STEP, step=True)

    heating.update(look(r1=closed), 5.0)
    opened = heating.update(look(r1=closed), 10.0)
    taken = heating.update(look(), 5.0)

    assert opened.relief is ReliefPhase.OPEN
    assert opened.sources["east"].value == opened.sources["west"].value == 1.0
    assert opened.sources["thermostat"].value == 19.0
    assert taken.relief is ReliefPhase.RETURNING


@pytest.mark.parametrize(
    ("reading", "opens"),
    [
        (look(pump=False), True),
        (look(), False),
        (look(pump=False, producer=ProducerReading(heating=False)), False),
        (look(pump=False, producer=ProducerReading(online=False)), False),
        (look(pump=False, producer=None), False),
    ],
)
def test_relief_needs_a_producer_that_heats_and_no_taker(
    reading: Reading, opens: bool
) -> None:
    heating = HeatingControl(HOUSE)
    heating.update(reading, 5.0)

    result = heating.update(reading, 10.0)

    assert (result.relief is ReliefPhase.OPEN) is opens


def test_relief_leaves_fixed_and_sleeping_valves_alone() -> None:
    heating = HeatingControl(HOUSE)
    reading = look(pump=False, east=SourceReading(mode=Mode.FIXED, fixed=0.2))
    heating.update(reading, 5.0)
    result = heating.update(reading, 10.0)
    assert result.sources["east"].value == 0.2
    assert result.sources["west"].value == 1.0

    asleep = RoomReading(20.0, 21.0, asleep=True)
    result = heating.update(look(bedroom=asleep, pump=False), 5.0)
    assert result.sources["west"].reason is Reason.ASLEEP


def test_the_circuit_pump_follows_the_relays() -> None:
    heating = HeatingControl(HOUSE)

    first = heating.update(look(pump=False), 100.0)
    second = heating.update(look(pump=False), 100.0)

    assert (first.pumps["box"], second.pumps["box"]) == (False, True)


def test_everything_closes_after_three_failed_plans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    heating = HeatingControl(HOUSE)
    before = heating.update(look(), STEP, step=True)

    def fail(*_args: object) -> dict[str, float]:
        raise ArithmeticError("no answer")

    monkeypatch.setattr(control, "make_plan", fail)
    results = [heating.update(look(), STEP, step=True) for _ in range(3)]
    monkeypatch.setattr(control, "make_plan", planning.make_plan)
    after = heating.update(look(), STEP, step=True)

    assert results[1].sources["east"].value == before.sources["east"].value
    assert results[2].sources["east"].reason is Reason.FAULT
    assert results[2].sources["east"].value == 0.0
    assert results[2].error == "no answer"
    assert after.sources["east"].reason is Reason.AUTO


def test_a_restored_control_goes_on_where_it_was() -> None:
    first = HeatingControl(HOUSE)
    for _ in range(5):
        first.update(look(), STEP, step=True)
    stored = json.loads(json.dumps(first.to_dict()))

    second = HeatingControl(HOUSE)
    second.restore(stored)

    assert second.update(look(), STEP, step=True) == first.update(look(), STEP, True)


def test_what_version_1_remembered_is_not_lost() -> None:
    first = HeatingControl(HOUSE)
    first.update(look(), STEP, step=True)
    stored: dict[str, Any] = {**first.to_dict(), "version": 1}
    for room in stored["rooms"].values():
        del room["planned"], room["reached"]
    for source in stored["sources"].values():
        del source["plan"], source["open_seconds"]

    second = HeatingControl(HOUSE)
    second.restore(stored)

    kitchen = second.update(look(), 5.0).rooms["kitchen"]
    assert kitchen.i_term == first.update(look(), 5.0).rooms["kitchen"].i_term > 0


def test_a_changed_house_keeps_what_is_not_changed() -> None:
    heating = HeatingControl(HOUSE)
    before = heating.update(look(), STEP, step=True)
    changed = replace(
        HOUSE, rooms=(replace(HOUSE.rooms[0], kp=0.4), HOUSE.rooms[1], HOUSE.rooms[2])
    )

    heating.set_house(changed)
    after = heating.update(look(), 0.0, step=True)

    assert after.rooms["kitchen"].i_term == before.rooms["kitchen"].i_term
    assert after.rooms["kitchen"].p_term == pytest.approx(0.4)
    assert after.sources["r1"].share == before.sources["r1"].share


def test_a_house_with_problems_is_refused_and_the_old_one_kept() -> None:
    heating = HeatingControl(HOUSE)
    broken = replace(HOUSE, sources=())

    with pytest.raises(ValueError, match="kitchen unknown_source"):
        heating.set_house(broken)

    assert heating.house is HOUSE


def test_a_reset_starts_the_integral_term_over() -> None:
    heating = HeatingControl(HOUSE)
    heating.update(look(), STEP, step=True)

    heating.reset_room("kitchen")

    assert heating.update(look(), 5.0).rooms["kitchen"].i_term == 0.0
