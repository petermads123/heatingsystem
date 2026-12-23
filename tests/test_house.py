from dataclasses import replace

from heatingsystem import (
    Circuit,
    HeatingType,
    House,
    Role,
    Room,
    Settings,
    Source,
    SourceKind,
    TypeSettings,
    default_types,
    find_problems,
)

FLOOR = HeatingType.FLOOR
BOX = Circuit("box", FLOOR, Role.TAKER)
RELAYS = (
    Source("r1", "box", SourceKind.ON_OFF),
    Source("r2", "box", SourceKind.ON_OFF),
)
HOUSE = House((BOX,), RELAYS, (Room("a", FLOOR, {"r1": 0.6, "r2": 0.4}),))


def codes(house: House) -> set[tuple[str, str]]:
    return {(problem.code, problem.field) for problem in find_problems(house)}


def test_a_sound_house_has_no_problems() -> None:
    assert find_problems(HOUSE) == ()
    assert find_problems(House()) == ()


def test_room_mistakes_are_found() -> None:
    def with_room(room: Room) -> set[tuple[str, str]]:
        return codes(replace(HOUSE, rooms=(room,)))

    assert with_room(Room("a", FLOOR, {})) == {("no_source", "coverage")}
    assert with_room(Room("a", FLOOR, {"x": 1.0})) == {("unknown_source", "coverage")}
    assert with_room(Room("a", FLOOR, {"r1": 0.7, "r2": 0.4})) == {
        ("too_much", "coverage")
    }
    assert with_room(Room("a", HeatingType.RADIATOR, {"r1": 1.0})) == {
        ("other_type", "coverage")
    }
    assert with_room(Room("a", FLOOR, {"r1": 1.0}, kp=6.0, priority=0.0)) == {
        ("range", "kp"),
        ("range", "priority"),
    }


def test_two_rooms_cannot_share_a_name_or_a_thermostat() -> None:
    house = House(
        (Circuit("radiators", HeatingType.RADIATOR),),
        (Source("t", "radiators", SourceKind.THERMOSTAT),),
        (
            Room("a", HeatingType.RADIATOR, {"t": 1.0}),
            Room("a", HeatingType.RADIATOR, {"t": 1.0}),
        ),
    )

    assert codes(house) == {("duplicate", ""), ("shared_thermostat", "coverage")}


def test_an_electric_circuit_has_neither_role_pump_nor_valves() -> None:
    circuit = Circuit("el", HeatingType.ELECTRIC_FLOOR, Role.RELIEF, has_pump=True)
    house = House((circuit,), (Source("v", "el", SourceKind.MODULATING),))

    assert codes(house) == {
        ("electric_role", "role"),
        ("electric_pump", "has_pump"),
        ("electric_kind", "kind"),
    }


def test_price_weights_must_sum_to_one() -> None:
    types = default_types() | {FLOOR: TypeSettings(price_weights=(0.5, 0.4))}

    assert codes(replace(HOUSE, types=types)) == {("weights", "price_weights")}


def test_more_relays_cannot_be_asked_open_than_may_be_open() -> None:
    limited = replace(HOUSE, circuits=(replace(BOX, max_open=1),))

    total = replace(limited, settings=Settings(min_open=2))
    each = replace(limited, settings=Settings(min_open=2, min_open_per_circuit=True))

    assert [(p.where, p.code) for p in find_problems(total)] == [
        ("settings", "too_few")
    ]
    assert [(p.where, p.code) for p in find_problems(each)] == [("circuit", "too_few")]
