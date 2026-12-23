# Development notes

What the code does not do yet, and questions nobody has answered yet. The change that resolves
an item deletes it, so this file only shows what is still open.

The items come from the plan files of earlier features. Those are no longer in the tree; list
them with `git ls-tree -r --name-only 24bdf13 development` and read one with
`git show 24bdf13:<path>`.

## Controller

- **`ki` change mid-run:** decide what it does to the accumulated integral. Either rescale it so
  the I-term stays continuous, or document that the caller should `reset()` after re-tuning.
- **Per-call setpoint:** `PIController.update(measured, setpoint)` stores the setpoint before the
  modulator runs, so a raise from the modulator leaves it changed. Compute from a local and write
  it last.
- **`PIController.__repr__`**, built from `to_dict()`.

## Modulator and validation

- **Public snapshot:** `SectionAllocator` and `PIController` both call `Modulator._to_dict` or
  `_from_dict` from another module. Make the pair public.
- **`_validation.window_length`** always names `history_length`. Give it a `name` parameter like
  the other helpers, and stop the module's docstring naming its callers.

## Allocator

- **Late command raise:** `update` issues the section commands outside its restore block, so a
  `Modulator.command` that raises for a later section would leave earlier windows and the room
  integrals advanced. Unreachable today: the duty is clamped and holds are validated.
- **`Room` internals:** a failed allocation restores a room's integral and demand but not its
  `PIController`'s one-slot history, and `from_dict` accepts a non-binary section history.
  Neither can be seen today; revisit if `Room` exposes a history or the snapshot is tightened.
- **Docstrings:** `from_dict` says holds go through "the same setters", but they are validated as
  `sections['HS1'].hold`. `hold`'s `Raises` reads as if a non-`str` section names `holds[...]`.
  The constructor's "every error names the path" does not fit the uncovered-rooms message. Say
  that a fractional hold is realised only to within about one slot of its level.

## Simulation (`test.py`)

- Record `pi_output` and draw it under the hold band, use `hs.OUTPUT_MIN`/`OUTPUT_MAX` instead of
  literals, and add a restart: snapshot mid-hold, rebuild with `from_dict`, and overlay a fresh
  controller's trajectory. All three change the same two signatures, so do them together.
- Move the room's first-order thermal model into the package as its own model.

## Tests

- Regroup `tests/test_pi_controller.py` by subject instead of by round, and collapse the
  validation matrices that are repeated across the test files.
