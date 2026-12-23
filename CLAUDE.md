# Working in this repo

`heatingsystem` is a Python (>= 3.13) package of heating-system models, used as
`import heatingsystem as hs` and driven from Home Assistant / AppDaemon on a fixed 5-minute
poll.

| Path | Holds |
|---|---|
| `src/heatingsystem/pi_controller/` | `PIController`: discrete-time PI with anti-windup, composes a `Modulator` |
| `src/heatingsystem/modulator/` | `Modulator`, `HeatingMode`: demand to actuator command, duty-cycle window, fixed-output hold |
| `src/heatingsystem/allocator/` | `SectionAllocator`, `Room`: one PI per room, on/off sections allocated by least squares |
| `src/heatingsystem/_validation.py` | the numeric checks every setting goes through |
| `tests/` | the pytest suite: one `test_<module>.py` per module, and `test_package.py` for the exports and the showcases |
| `test.py` | a matplotlib simulation of the controller, not a test |

A new model gets its own subpackage, re-exported from `src/heatingsystem/__init__.py`. The
docstrings are the contract: read them before changing behaviour, and change them with it.
`README.md` shows how each model is used, `DEVELOPMENT.md` lists what is still open.

## Design rules

- **The package stays simple.** No timing, no I/O and no Home Assistant in it. Turning sensor
  states into numbers and deciding when a sensor is dead is the caller's job.
- **Bad input raises**, through `_validation`, with an error naming the argument and the value.
  A failed call must leave the running state as it was.
- **Snapshots are a stored format.** Callers save what `to_dict()` returns and hand it to
  `from_dict()` later, so a changed key breaks them.

## How to work

- **Agree the what, decide the how.** Ask when it is unclear what is wanted, one question at a
  time. How to build it is your call; for a large change, say the plan in a few lines first.
- **A defect:** find the cause before changing anything. Reproduce it with a failing test, then
  fix the cause, not the symptom.
- **Branches** are named `type/kebab-case` (`feat/`, `fix/`, `refactor/`, `docs/`, `chore/`). A
  hosted session that may push only its own branch uses that one. Never commit to `main`;
  GitHub refuses a direct push.
- **Tests** follow the `testing` skill: few, and only where they prove something. The
  `test-writer` agent can write them and the `test-runner` agent runs the checks.
- **Finish with `/ship`**: README, version, pull request, CI.
- **Merging is the user's.** Merge only when told to in so many words, and with CI green.

## Versions

The version is in `pyproject.toml`, with one short entry per version in `DEVLOG.md`. Only a
change to the package raises it; documentation, tests and Claude's own files do not.

| Bump | For |
|---|---|
| `major` | anything that can break an existing caller: a removed or renamed name, a changed return type or snapshot key, a new required argument |
| `minor` | new features and names; callers keep working unchanged |
| `patch` | fixes and refactors |

## Commands

From the repo root, with `.venv` active (`pip install -e ".[dev]"`):

```
pytest
ruff check .
ruff format --check .
mypy
```

CI runs the same four on every pull request. A hook runs Ruff on every `.py` file you edit, and
`.claude/rules/python.md` loads with the first one you open.
