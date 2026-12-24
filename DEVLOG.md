# Devlog

One short entry per version, newest first: what changed and why. `/ship` adds it when a change
raises the version.

## 3.1.0 — 2026-12-24

The plan gives every room the amount it wishes for, and the price and the other weights only decide
when. Before, the amount was one weight among the others, so a room could be left short late in the
plan, where being behind had little time to cost anything. It hit the radiators most, which are
planned only 3 hours ahead. A caller changes nothing.

## 3.0.0 — 2026-12-24

One plan for the hours ahead instead of an opening for now. The wish of a room now covers both the
hours behind, which are fixed, and the hours ahead, which are planned in quarters. The price, the
limits on open relays, the priority and the evenness are weights in the same sum, and so is a small
cost of switching. Before, a cheap hour could give heat to a room that did not ask for it, and the
relays were chosen without knowing what came next. On five days from a real house the new plan
bought the same comfort for a tenth less, with less than half as many starts of the relays.

A caller must change this:

- `Settings` has `price_weight` for the whole house and `switch_weight`. `Room.price_strength`,
  `Room.comfort_band`, `Settings.room_weight` and `Settings.circuit_weight` are gone.
- `TypeSettings` has `hours_back` for `window_hours`, and `payback_hours` is gone.
- `RoomResult` has `planned`, `reached`, `hours_back` and `hours_ahead` for `ratio`, `shifted`,
  `account` and `heat`. `delivered` is what valves gave in the hours back too, not only relays.
- `SourceResult` has `plan` for `opening`, and `Result` has `slot_hours`.
- `make_plan`, `heat_costs` and the classes for them replace `allocate`, `choose_relays`,
  `price_ratio` and `PriceAccount`.

A snapshot from 2.0.0 can still be restored, and the integral terms go on from it.

## 2.0.0 — 2026-12-23

A new package, written from scratch. Nothing from 1.x is left, and no 1.x snapshot can be read.

`HeatingControl` runs a whole house instead of one controller per room: a PI controller per room,
prices for the coming hours, one allocation across rooms and sources, relays that take turns, and
the guards for sleep, a still producer, relief and the circuits' pumps. A house is plain data that
`find_problems` checks, so it can be edited on a page and taken over while running.
