"""Runs an invented house through two winter days, to try settings before they are used.

Change a number in `build_house` or in `main`, run ``python examples/simulate.py`` and compare
the table. The house is simple physics: every room loses heat to the outside, and an open
source warms it with a delay. It shows how the parts of the control work together, not what a
real house will do. The steps are half an hour long, twice the usual, so it is done within a
minute.
"""

import math
from dataclasses import dataclass, replace

from heatingsystem import (
    Circuit,
    HeatingControl,
    HeatingType,
    House,
    ProducerReading,
    Reading,
    Role,
    Room,
    RoomReading,
    Settings,
    Source,
    SourceKind,
    SourceReading,
)

DAY_PRICES = (
    *(1.6, 1.5, 1.4, 1.4, 1.4, 1.5, 1.9, 2.4, 2.6, 2.3, 2.0, 1.8),
    *(1.7, 1.7, 1.8, 2.1, 2.6, 3.1, 3.2, 2.9, 2.4, 2.1, 1.9, 1.7),
)
"""An ordinary winter day: the price of each hour, dearest in the early evening."""


@dataclass(frozen=True, slots=True)
class Physics:
    """How a room warms and cools.

    Attributes:
        loss: The share of the difference to the outside that is lost each hour.
        power: °C per hour at full heat.
        delay: Hours before the heat of an open source has reached the room.
        start: The temperature the simulation starts at.
    """

    loss: float
    power: float
    delay: float
    start: float


@dataclass(frozen=True, slots=True)
class RoomScore:
    """How a room did.

    Attributes:
        average: The average temperature.
        off: The average distance from the setpoint.
        paid: The average price of its heat, compared with the average price.
        switches: How many times its relays switched on in a day.
    """

    average: float
    off: float
    paid: float
    switches: float


@dataclass(frozen=True, slots=True)
class Score:
    """How the whole house did.

    Attributes:
        rooms: The rooms, by id.
        open_hours: The share of the time each number of relays was open.
        relief_starts: How many times a day the relief valves opened.
    """

    rooms: dict[str, RoomScore]
    open_hours: dict[int, float]
    relief_starts: float


def build_house() -> tuple[House, dict[str, Physics], dict[str, float]]:
    """Return the invented house, its physics and its setpoints.

    Returns:
        The house, and the physics and the setpoint of each room.
    """
    floor, radiator = HeatingType.FLOOR, HeatingType.RADIATOR
    relays = [Source(f"relay_{n}", "box", SourceKind.ON_OFF) for n in range(1, 6)]
    valves = [Source(f"valve_{n}", "radiators", SourceKind.MODULATING) for n in (1, 2)]
    house = House(
        circuits=(
            Circuit("box", floor, Role.TAKER, max_open=3, has_pump=True),
            Circuit("radiators", radiator, Role.RELIEF),
        ),
        sources=(*relays, *valves),
        rooms=(
            Room("living", floor, {"relay_1": 0.4, "relay_2": 0.6}, priority=0.6),
            Room("kitchen", floor, {"relay_3": 0.5, "relay_4": 0.5}),
            Room("study", floor, {"relay_1": 0.7, "relay_5": 0.3}),
            Room(
                "bedroom", radiator, {"valve_1": 0.5, "valve_2": 0.5}, kp=0.75, ki=0.02
            ),
        ),
        settings=Settings(step=1800.0),
    )
    physics = {
        "living": Physics(0.010, 0.55, 2.0, 21.5),
        "kitchen": Physics(0.012, 0.70, 2.0, 21.8),
        "study": Physics(0.010, 0.50, 2.0, 21.0),
        "bedroom": Physics(0.020, 1.60, 0.25, 19.0),
    }
    setpoints = {"living": 22.0, "kitchen": 22.0, "study": 21.0, "bedroom": 19.0}
    return house, physics, setpoints


def simulate(
    house: House,
    physics: dict[str, Physics],
    setpoints: dict[str, float],
    days: int = 6,
    warm_up_days: int = 4,
    tick: float = 60.0,
) -> Score:
    """Run the house and score the days after the warm-up.

    Args:
        house: The house.
        physics: How each room warms and cools.
        setpoints: The setpoint of each room.
        days: How many days to run.
        warm_up_days: How many of them to leave out of the score.
        tick: Seconds between two updates of the control.

    Returns:
        The score.
    """
    control = HeatingControl(house)
    temperatures = {id_: item.start for id_, item in physics.items()}
    arriving = dict.fromkeys(physics, 0.0)
    values = {source.id: 0.0 for source in house.sources}
    pumps: dict[str, bool | None] = {}
    relays = [s.id for s in house.sources if s.kind is SourceKind.ON_OFF]
    count = 0
    totals = {id_: [0.0] * 5 for id_ in physics}
    open_count: dict[int, int] = {}
    relief_starts, relief_before = 0, False
    average_price = sum(DAY_PRICES) / len(DAY_PRICES)

    for index in range(round(days * 86400 / tick)):
        hour = index * tick / 3600
        outside = 2.0 + 3.0 * math.sin((hour - 9) / 24 * 2 * math.pi)
        heat = {
            room.id: sum(share * values[id_] for id_, share in room.coverage.items())
            / sum(room.coverage.values())
            for room in house.rooms
        }
        for id_, item in physics.items():
            hours = tick / 3600
            arriving[id_] += (heat[id_] - arriving[id_]) * hours / item.delay
            temperatures[id_] += hours * (
                item.power * arriving[id_] - item.loss * (temperatures[id_] - outside)
            )
        reading = Reading(
            rooms={
                id_: RoomReading(temperatures[id_], setpoints[id_]) for id_ in physics
            },
            sources={
                id_: SourceReading(on=value > 0, position=value)
                for id_, value in values.items()
            },
            pumps=pumps,
            producer=ProducerReading(online=True, heating=True, pump_on=True),
            prices=[DAY_PRICES[int(hour + ahead) % 24] for ahead in range(24)],
            slot_hours=1.0,
        )
        step = index % round(house.settings.step / tick) == 0
        result = control.update(reading, tick, step=step)
        before = dict(values)
        values = {id_: item.value or 0.0 for id_, item in result.sources.items()}
        pumps = dict(result.pumps)

        in_relief = any(item.reason == "relief" for item in result.sources.values())
        if hour >= warm_up_days * 24:
            count += 1
            relief_starts += in_relief and not relief_before
            number = sum(values[id_] > 0 for id_ in relays)
            open_count[number] = open_count.get(number, 0) + 1
            for room in house.rooms:
                total = totals[room.id]
                total[0] += temperatures[room.id]
                total[1] += abs(temperatures[room.id] - setpoints[room.id])
                total[2] += heat[room.id] * DAY_PRICES[int(hour) % 24] / average_price
                total[3] += heat[room.id]
                total[4] += sum(
                    values[id_] > 0 and before[id_] == 0
                    for id_ in room.coverage
                    if id_ in relays
                )
        relief_before = in_relief

    scored = days - warm_up_days
    return Score(
        rooms={
            id_: RoomScore(
                average=total[0] / count,
                off=total[1] / count,
                paid=total[2] / total[3] if total[3] else 1.0,
                switches=total[4] / scored,
            )
            for id_, total in totals.items()
        },
        open_hours={n: open_count[n] / count for n in sorted(open_count)},
        relief_starts=relief_starts / scored,
    )


def main() -> None:
    """Compare the house with and without the price."""
    house, physics, setpoints = build_house()
    without = replace(house, settings=replace(house.settings, price_weight=0.0))

    scores = {
        "price on": simulate(house, physics, setpoints),
        "price off": simulate(without, physics, setpoints),
    }

    for name, score in scores.items():
        print(f"{name}\n  {'room':10} average    off  heat price  switched on")
        for id_, room in score.rooms.items():
            print(
                f"  {id_:10} {room.average:5.1f} °C {room.off:4.2f}°"
                f"  {room.paid:9.0%}  {room.switches:6.1f} a day"
            )
        spread = ", ".join(f"{n}: {share:.0%}" for n, share in score.open_hours.items())
        print(f"  relays open  {spread}")
        print(f"  relief       {score.relief_starts:.1f} times a day\n")


if __name__ == "__main__":
    main()
