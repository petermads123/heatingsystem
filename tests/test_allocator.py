"""Tests for the multi-room allocator (heatingsystem.allocator).

With ``kp=1`` and ``ki=0`` a room's demand is exactly ``setpoint - measured``,
clamped to ``[0, 1]``, so a test states the demands it wants and compares the
duties with a hand calculation.
"""

import json
import math
from collections.abc import Mapping
from types import SimpleNamespace

import numpy as np
import pytest

from heatingsystem.allocator import allocator as allocator_module
from heatingsystem.allocator.allocator import SectionAllocator
from heatingsystem.modulator.modulator import Modulator
from heatingsystem.pi_controller.pi_controller import PIController

SETPOINT = 21.0

# Two rooms share HS2; R3 has a section of its own that covers half its floor.
SECTIONS = {
    "HS1": {"R1": 0.7},
    "HS2": {"R1": 0.3, "R2": 0.3},
    "HS3": {"R2": 0.7},
    "HS4": {"R3": 0.5},
}


def rooms(**weights: tuple[float, float]) -> dict[str, dict[str, float]]:
    """R1 to R3 with priority 1 and evenness 0, unless given as (priority, evenness)."""
    chosen = {"R1": (1.0, 0.0), "R2": (1.0, 0.0), "R3": (1.0, 0.0), **weights}
    return {name: {"priority": p, "evenness": e} for name, (p, e) in chosen.items()}


def build(
    sections: Mapping[str, Mapping[str, float]] = SECTIONS,
    history_length: int = 24,
    **weights: tuple[float, float],
) -> SectionAllocator:
    return SectionAllocator(
        rooms(**weights), sections, kp=1.0, ki=0.0, history_length=history_length
    )


def temperatures(**demands: float) -> dict[str, float | None]:
    """Temperatures that give R1, R2 and R3 the stated demands, 0 if not stated."""
    wanted = {"R1": 0.0, "R2": 0.0, "R3": 0.0, **demands}
    return {name: SETPOINT - demand for name, demand in wanted.items()}


def duties(a: SectionAllocator) -> dict[str, float]:
    assert a.duty is not None
    return a.duty


def state(a: SectionAllocator) -> tuple[object, ...]:
    """Everything a failed call must leave alone."""
    terms = {n: (r.demand, r.error, r.p_term, r.i_term) for n, r in a.rooms.items()}
    return (a.to_dict(), a.duty, terms)


def readings(step: int) -> dict[str, float]:
    """Varied temperatures that also drive the rooms into both saturations."""
    return {f"R{i}": SETPOINT + 3.0 * math.sin(step / 7.0 + 2.0 * i) for i in (1, 2, 3)}


# --- Layout ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("room_changes", "section_changes", "message"),
    [
        ({"R1": {"priority": 0.0, "evenness": 0.0}}, {}, r"rooms\['R1'\]\.priority"),
        ({"R1": {"priority": 1.1, "evenness": 0.0}}, {}, r"rooms\['R1'\]\.priority"),
        ({"R1": {"priority": 1.0, "evenness": 1.1}}, {}, r"rooms\['R1'\]\.evenness"),
        ({"R1": {"priority": 1.0}}, {}, r"rooms\['R1'\]: .*'evenness'"),
        ({"": {"priority": 1.0, "evenness": 0.0}}, {}, "rooms names must be non-empty"),
        ({}, {"HS1": {"R1": 0.0}}, r"sections\['HS1'\]\['R1'\]"),
        ({}, {"HS1": {"R1": 1.1}}, r"sections\['HS1'\]\['R1'\]"),
        ({}, {"HS1": {"R1": 0.8}}, r"rooms\['R1'\] coverages sum to 1\.1"),
        ({}, {"HS1": {"R9": 0.5}}, r"sections\['HS1'\] names unknown room 'R9'"),
        ({}, {"HS1": {}}, r"sections\['HS1'\] must cover"),
        ({}, {"HS4": {"R1": 1e-10}}, r"rooms \['R3'\] are covered by no section"),
    ],
)
def test_a_bad_layout_is_refused_naming_the_path(
    room_changes: dict[str, dict[str, float]],
    section_changes: dict[str, dict[str, float]],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        SectionAllocator({**rooms(), **room_changes}, {**SECTIONS, **section_changes})


def test_round_off_and_widely_shared_sections_are_accepted() -> None:
    # R1's coverages sum to 1 + 1e-10, and HS1 covers 1.7 in all.
    sections = {
        "HS1": {"R1": 0.7, "R2": 1.0},
        "HS2": {"R1": 0.3000000001},
        "HS3": {"R3": 1.0},
    }
    assert build(sections).sections == sections


def test_a_bad_shared_gain_is_named_as_the_argument() -> None:
    with pytest.raises(ValueError, match="^kp "):
        SectionAllocator(rooms(), SECTIONS, kp=math.nan)


def test_returned_mappings_do_not_reach_the_allocator() -> None:
    a = build()
    a.update(temperatures(R1=0.5))
    before = state(a)
    a.sections["HS1"]["R1"] = 0.1
    a.holds["HS1"] = 0.0
    duties(a)["HS1"] = 9.0
    with pytest.raises(TypeError):
        a.rooms["R1"] = a.rooms["R2"]  # type: ignore[index]  # read-only at runtime
    assert state(a) == before


# --- Allocation --------------------------------------------------------------


def test_feasible_demands_are_met_exactly() -> None:
    a = build()
    commands = a.update(temperatures(R1=0.1, R2=0.6, R3=0.4))
    duty = duties(a)
    assert 0.7 * duty["HS1"] + 0.3 * duty["HS2"] == pytest.approx(0.1)
    assert 0.3 * duty["HS2"] + 0.7 * duty["HS3"] == pytest.approx(0.6)
    # HS4 covers half of R3, and demand is relative to the covered half.
    assert duty["HS4"] == pytest.approx(0.4)
    assert list(commands) == list(SECTIONS)
    assert set(commands.values()) <= {0.0, 1.0}


@pytest.mark.parametrize(
    ("demands", "r1", "r2", "want"),
    [
        # Evenness 0.1 picks the exact fit with u1 = u2: 0.1, then (0.6 - 0.03) / 0.7.
        ((0.1, 0.6), (1.0, 0.1), (1.0, 0.0), (0.1, 0.1, 0.57 / 0.7)),
        # Evenness 1 in both rooms: stationarity at u2 = 0.35, by hand.
        ((0.1, 0.6), (1.0, 1.0), (1.0, 1.0), (34.3 / 198, 0.35, 104.3 / 198)),
        # An active-set solve of the cost, independent of the allocator.
        ((0.1, 0.6), (0.3, 1.0), (1.0, 1.0), (0.21266511, 0.48461538, 0.56620047)),
        ((0.3, 1.0), (1.0, 0.1), (1.0, 0.0), (0.19776876, 0.64503043, 1.0)),
    ],
)
def test_evenness_and_priority_match_the_worked_examples(
    demands: tuple[float, float],
    r1: tuple[float, float],
    r2: tuple[float, float],
    want: tuple[float, float, float],
) -> None:
    a = build(R1=r1, R2=r2)
    a.update(temperatures(R1=demands[0], R2=demands[1]))
    assert list(duties(a).values()) == pytest.approx([*want, 0.0], abs=1e-6)


@pytest.mark.parametrize(("p1", "p2", "want"), [(1.0, 0.25, 0.8), (0.25, 1.0, 0.2)])
def test_a_conflict_on_a_shared_section_is_settled_by_priority(
    p1: float, p2: float, want: float
) -> None:
    # One section heats both rooms; R1 wants 1 and R2 wants 0: u = p1 / (p1 + p2).
    a = build(
        {"HS1": {"R1": 1.0, "R2": 1.0}, "HS2": {"R3": 1.0}},
        R1=(p1, 0.0),
        R2=(p2, 0.0),
    )
    a.update(temperatures(R1=1.0))
    assert duties(a)["HS1"] == pytest.approx(want)


def test_a_feasible_demand_survives_an_extreme_priority_ratio() -> None:
    a = build(R2=(1e-30, 0.0))
    a.update(temperatures(R1=0.1, R2=0.6))
    duty = duties(a)
    assert 0.7 * duty["HS1"] + 0.3 * duty["HS2"] == pytest.approx(0.1, abs=1e-6)
    assert 0.3 * duty["HS2"] + 0.7 * duty["HS3"] == pytest.approx(0.6, abs=1e-6)


def cost(a: SectionAllocator, duty: Mapping[str, float]) -> float:
    """The documented cost, written from the public surface only."""
    total = 0.0
    for name, room in a.rooms.items():
        cover = {s: c[name] for s, c in a.sections.items() if name in c}
        heat = sum(c * duty[s] for s, c in cover.items()) / sum(cover.values())
        mean = sum(duty[s] for s in cover) / len(cover)
        spread = sum((duty[s] - mean) ** 2 for s in cover)
        assert room.demand is not None
        total += room.priority * ((room.demand - heat) ** 2 + room.evenness * spread)
    return total


@pytest.mark.parametrize("seed", range(20))
def test_no_change_of_one_duty_lowers_the_documented_cost(seed: int) -> None:
    # The cost is convex and the duties are bounded one by one, so a point that no
    # single duty can improve is the minimum.
    rng = np.random.default_rng(seed)
    names = ["R1", "R2", "R3"]
    weights = rng.random((5, 3)) * (rng.random((5, 3)) < 0.6)
    weights[rng.integers(5, size=3), range(3)] += 0.5  # every room is covered
    coverage = weights / weights.sum(axis=0) * rng.uniform(0.3, 1.0, size=3)
    sections = {
        f"HS{i}": {n: float(c) for n, c in zip(names, row, strict=True) if c > 0}
        for i, row in enumerate(coverage)
        if row.any()
    }
    chosen = {
        n: {"priority": float(rng.uniform(0.05, 1.0)), "evenness": float(rng.random())}
        for n in names
    }
    a = SectionAllocator(chosen, sections, kp=1.0, ki=0.0)
    a.update(temperatures(**{n: float(rng.random()) for n in names}))

    duty = duties(a)
    best = cost(a, duty)
    for section, level in duty.items():
        assert 0.0 <= level <= 1.0
        for step in (-1e-4, 1e-4):
            moved = min(1.0, max(0.0, level + step))
            assert cost(a, {**duty, section: moved}) >= best - 1e-12


def test_a_room_with_its_own_section_behaves_like_a_pi_controller() -> None:
    a = SectionAllocator(rooms(), SECTIONS, kp=0.4, ki=0.02, history_length=6)
    twin = PIController(0.4, 0.02, "floor_heating", history_length=6)
    room = a.rooms["R3"]
    for step in range(120):
        if step == 60:
            room.setpoint = twin.setpoint = 19.5
            room.kp = twin.kp = 0.6
            room.ki = twin.ki = 0.05
        measured = readings(step)
        assert a.update(measured)["HS4"] == twin.update(measured["R3"])
        assert room.demand == twin.pi_output
        assert room.integral == twin.integral
        assert (room.error, room.p_term, room.i_term) == (
            twin.error,
            twin.p_term,
            twin.i_term,
        )
    assert a.history["HS4"] == twin.history


# --- Readings and failures ---------------------------------------------------


@pytest.mark.parametrize(
    ("measured", "error", "message"),
    [
        ({"R1": 20.0, "R2": 20.0}, ValueError, r"missing rooms \['R3'\]"),
        ({**temperatures(), "R9": 20.0}, ValueError, r"unknown rooms \['R9'\]"),
        ({**temperatures(), "R3": math.nan}, ValueError, r"measured\['R3'\]"),
        ({**temperatures(), "R3": "unavailable"}, TypeError, r"measured\['R3'\]"),
        ([20.0, 20.0, 20.0], TypeError, "measured must be a mapping"),
    ],
)
def test_refused_measurements_change_nothing(
    measured: object, error: type[Exception], message: str
) -> None:
    a = build()
    a.update(temperatures(R1=0.5))
    before = state(a)
    with pytest.raises(error, match=message):
        a.update(measured)  # type: ignore[arg-type]  # refused at runtime
    assert state(a) == before


@pytest.mark.parametrize(("value", "status"), [(math.nan, 1), (0.5, 0)])
def test_a_failed_solve_restores_every_room(
    monkeypatch: pytest.MonkeyPatch, value: float, status: int
) -> None:
    a = SectionAllocator(rooms(), SECTIONS)
    a.update(readings(1))
    before = state(a)
    failed = SimpleNamespace(x=np.full(3, value), status=status)
    monkeypatch.setattr(allocator_module, "lsq_linear", lambda *_, **__: failed)
    with pytest.raises(ArithmeticError, match="did not converge"):
        a.update(readings(5))
    assert state(a) == before


def test_a_room_without_a_reading_keeps_its_last_demand() -> None:
    a = SectionAllocator(rooms(), SECTIONS, kp=0.5, ki=0.1)
    first: dict[str, float | None] = {"R1": 20.8, "R2": 20.5, "R3": None}
    a.update(first)
    assert a.rooms["R3"].demand is None
    assert duties(a)["HS4"] == 0.0  # no reading yet counts as no demand

    a.update({"R1": 20.8, "R2": 20.5, "R3": 20.0})
    demand = a.rooms["R3"].demand
    r1, r3 = a.rooms["R1"].integral, a.rooms["R3"].integral
    a.update({"R1": 20.8, "R2": 20.5, "R3": None})
    assert (a.rooms["R3"].demand, a.rooms["R3"].integral) == (demand, r3)
    assert duties(a)["HS4"] == demand == pytest.approx(0.6)
    assert a.rooms["R1"].integral > r1  # the other rooms step as usual


# --- Holds -------------------------------------------------------------------


def test_free_sections_compensate_for_a_held_one_until_release() -> None:
    a = build()
    a.hold("HS3", 0.0)
    assert a.duty is None  # takes effect at the next update
    a.update(temperatures(R2=0.3))
    # HS2 alone: minimise (0.3 u)^2 + (0.3 - 0.3 u)^2, with HS1 at 0.
    assert duties(a) == pytest.approx({"HS1": 0.0, "HS2": 0.5, "HS3": 0.0, "HS4": 0.0})
    assert a.holds == {"HS1": None, "HS2": None, "HS3": 0.0, "HS4": None}

    a.hold("HS3", None)
    a.update(temperatures(R2=0.3))
    assert 0.3 * duties(a)["HS2"] + 0.7 * duties(a)["HS3"] == pytest.approx(0.3)


@pytest.mark.parametrize(("level", "want"), [(0.0, 1 / 3), (1.0, 2 / 3)])
def test_evenness_counts_a_held_level(level: float, want: float) -> None:
    # (d - (L + u) / 2)^2 + (L - u)^2 / 2 with d = 0.5: u = (d + L / 2) / 1.5.
    a = build(
        {"HS1": {"R1": 0.2}, "HS2": {"R1": 0.2}, "HS3": {"R2": 1.0, "R3": 1.0}},
        R1=(1.0, 1.0),
    )
    a.hold("HS1", level)
    a.update(temperatures(R1=0.5))
    assert duties(a)["HS2"] == pytest.approx(want)


def test_held_sections_modulate_their_level_whatever_the_demand() -> None:
    a = build(history_length=8)
    levels = {"HS1": 0.3, "HS2": 0.0, "HS3": 1.0, "HS4": 0.6}  # none is free
    for section, level in levels.items():
        a.hold(section, level)
    twins = {s: Modulator("floor_heating", history_length=8) for s in levels}
    for step in range(20):
        commands = a.update(readings(step))
        assert commands == {s: twins[s].command(levels[s]) for s in levels}
    assert duties(a) == levels
    assert a.rooms["R1"].demand is not None  # the PI loops keep running


@pytest.mark.parametrize(
    ("section", "level", "error", "message"),
    [
        ("HS9", 0.5, ValueError, "unknown section 'HS9'; known sections are"),
        (4, 0.5, TypeError, "section must be a str"),
        ("HS1", 1.5, ValueError, r"holds\['HS1'\] .*got 1\.5"),
    ],
)
def test_a_refused_hold_keeps_the_previous_one(
    section: str, level: float, error: type[Exception], message: str
) -> None:
    a = build()
    a.hold("HS1", 0.25)
    with pytest.raises(error, match=message):
        a.hold(section, level)
    assert a.holds["HS1"] == 0.25


# --- Snapshot ----------------------------------------------------------------


def test_snapshot_format_is_stable() -> None:
    # Callers store this: a changed key or type breaks their saved snapshots.
    a = SectionAllocator(
        {"R1": {"priority": 0.5, "evenness": 0.1}}, {"HS1": {"R1": 0.5}}
    )
    a.hold("HS1", 1.0)
    a.update({"R1": 20.0})
    assert json.dumps(a.to_dict()) == (
        '{"history_length": 24, "rooms": {"R1": {"priority": 0.5, "evenness": 0.1, '
        '"setpoint": 21.0, "kp": 0.3, "ki": 0.015, "integral": 1.0}}, '
        '"sections": {"HS1": {"coverage": {"R1": 0.5}, "history": [1.0], '
        '"hold": 1.0}}}'
    )


def test_a_restored_allocator_continues_like_the_original() -> None:
    original = SectionAllocator(
        rooms(R1=(0.5, 0.2)), SECTIONS, kp=0.4, ki=0.02, history_length=6
    )
    original.rooms["R2"].setpoint = 19.0
    original.hold("HS4", 0.3)
    for step in range(10):
        original.update(readings(step))

    restored = SectionAllocator.from_dict(json.loads(json.dumps(original.to_dict())))
    assert restored.to_dict() == original.to_dict()
    assert restored.duty is None
    assert restored.rooms["R1"].demand is None
    for step in range(10, 40):
        assert restored.update(readings(step)) == original.update(readings(step))


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("history_length",), 0, "^history_length "),
        (("rooms", "R1", "priority"), 0.0, r"^rooms\['R1'\]\.priority "),
        (("rooms", "R1", "integral"), math.nan, r"^rooms\['R1'\]\.integral "),
        (("rooms", "R1", "colour"), 1, r"^rooms\['R1'\]: .*'colour'"),
        (("sections", "HS1", "coverage"), {"R1": 2}, r"^sections\['HS1'\]\['R1'\] "),
        (("sections", "HS1", "hold"), 1.5, r"^sections\['HS1'\]\.hold "),
        (("sections", "HS1", "history"), [2.0], r"^sections\['HS1'\]\.history\[0\] "),
        # The 1.0.0 format had shares in place of coverage and hold.
        (("sections", "HS1"), {"shares": {}, "history": []}, "'coverage', 'hold'"),
    ],
)
def test_from_dict_refuses_a_bad_snapshot_naming_the_path(
    path: tuple[str, ...], value: object, message: str
) -> None:
    data = json.loads(json.dumps(build().to_dict()))
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match=message):
        SectionAllocator.from_dict(data)


# --- Changing the layout -----------------------------------------------------


def used_allocator() -> SectionAllocator:
    a = SectionAllocator(rooms(), SECTIONS, kp=0.4, ki=0.02, history_length=6)
    a.rooms["R2"].setpoint = 20.0
    a.hold("HS3", 0.5)
    for step in range(9):
        a.update(readings(step))
    return a


def test_with_layout_without_arguments_copies_the_allocator() -> None:
    a = used_allocator()
    before = state(a)
    copy = a.with_layout()
    assert state(copy) == before
    for step in range(9, 20):
        copy.update({**readings(step), "R1": None})
    assert state(a) == before  # the copy shares nothing with the original
    for step in range(9, 20):
        a.update({**readings(step), "R1": None})
    assert state(a) == state(copy)


def test_with_layout_keeps_state_by_name_and_starts_the_rest_fresh() -> None:
    a = used_allocator()
    new = a.with_layout(
        {
            "R2": {"priority": 0.5, "evenness": 0.2},
            "R4": {"priority": 1.0, "evenness": 0.0},
        },
        {"HS3": {"R2": 0.6}, "HS5": {"R2": 0.4, "R4": 1.0}},
        history_length=4,
    )
    kept, old = new.rooms["R2"], a.rooms["R2"]
    assert (kept.priority, kept.evenness) == (0.5, 0.2)
    for name in ("setpoint", "kp", "ki", "integral", "demand", "error", "i_term"):
        assert getattr(kept, name) == getattr(old, name)
    added = new.rooms["R4"]
    assert (added.kp, added.ki, added.setpoint) == (0.3, 0.015, 21.0)
    assert (added.integral, added.demand) == (0.0, None)
    assert new.history == {"HS3": a.history["HS3"][-4:], "HS5": ()}
    assert new.holds == {"HS3": 0.5, "HS5": None}
    assert new.duty is None  # the sections are not the same


def test_with_layout_refuses_what_the_constructor_refuses() -> None:
    a = used_allocator()
    before = state(a)
    with pytest.raises(ValueError, match=r"sections\['HS1'\] names unknown room 'R1'"):
        a.with_layout({"R2": {"priority": 1.0, "evenness": 0.0}})
    assert state(a) == before
