# Working in this repo

`heatingsystem` is a Python (>= 3.13) package that decides how far every heat source in a house
opens. It is imported by an AppDaemon app in Home Assistant, which reads the sensors, keeps the
time and sends the commands. `README.md` explains what it does and how it is used.

| Path | Holds |
|---|---|
| `src/heatingsystem/house.py` | the house as data, the ranges of its numbers, `find_problems` |
| `src/heatingsystem/pi.py` | the PI controller of a room |
| `src/heatingsystem/price.py` | what heat costs in each slot ahead |
| `src/heatingsystem/lookback.py` | how far open a source has been in the latest hours |
| `src/heatingsystem/planning.py` | the plan for the hours ahead: the sum, its solver, the relays |
| `src/heatingsystem/guards.py` | sleep, blocking, the circuit pump, relief |
| `src/heatingsystem/control.py` | `HeatingControl`: readings in, commands out, the order of precedence |
| `src/heatingsystem/_validation.py` | the number checks |
| `examples/simulate.py` | an invented house to try settings on |
| `tests/` | one `test_<module>.py` per module |

Everything public is re-exported from `src/heatingsystem/__init__.py`. The docstrings are the
contract: read them before changing behaviour, and change them with it.

## Design rules

- **Calculation only.** No clock, no I/O and no Home Assistant. Time comes in as seconds since the
  update before.
- **Units.** Shares are 0 to 1, temperatures °C, gains per °C and per hour, `Settings` in seconds.
- **The integral term is in the unit of the wish**, and grows with the time that has passed, so
  neither a new gain nor another step length makes it jump.
- **The limits on open relays are pressures, not guarantees.** That is decided; do not add a rule
  that forces a relay open or closed.
- **The price never gives heat.** The cheapest slot costs 0, so a room that asks for nothing gets
  nothing.
- **Mistakes in a house are listed, not raised**, by `find_problems`. Wrong numbers in a call raise,
  naming the value.
- **Snapshots are a stored format.** A changed key needs a new `SNAPSHOT_VERSION`.

## How to work

- **Agree the what, decide the how.** Ask when it is unclear what is wanted, one question at a
  time. How to build it is your call; for a large change, say the plan in a few lines first.
- **A defect:** find the cause before changing anything. Reproduce it with a failing test, then
  fix the cause, not the symptom.
- **Branches** are named `type/kebab-case` (`feat/`, `fix/`, `refactor/`, `docs/`, `chore/`). A
  hosted session that may push only its own branch uses that one. Never commit to `main`; GitHub
  refuses a direct push.
- **Tests** follow the `testing` skill: few, and only where they prove something.
- **Finish with `/ship`**: README, version, pull request, CI.
- **Merging is the user's.** Merge only when told to in so many words, and with CI green.

## Versions

The version is in `pyproject.toml`, with one short entry per version in `DEVLOG.md`. Only a change
to the package raises it; documentation, tests and Claude's own files do not.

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
