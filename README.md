# heatingsystem

Decides how far every heat source in a house opens: which relays are on, how far each valve is
open, and what each thermostat is set to. It is pure calculation. The caller reads the sensors,
keeps the time and sends the commands.

Requires Python 3.13 or newer, NumPy and SciPy.

```
pip install https://github.com/petermads123/heatingsystem/archive/<commit>.zip
```

## The house

A house is described once, as data:

| Part | What it is |
|---|---|
| `Room` | Something held at a temperature. It has one heating type and is covered by sources |
| `Source` | A relay (`on_off`), a valve (`modulating`) or a `thermostat` |
| `Circuit` | Sources that belong together, such as a relay box. It can have a pump, a limit on open relays, and a role: `taker` or `relief` |
| `TypeSettings` | How far a heating type looks ahead at prices and back at its relays |
| `Settings` | What holds for the whole house |

```python
import heatingsystem as hs

house = hs.House(
    circuits=(hs.Circuit("box", hs.HeatingType.FLOOR, hs.Role.TAKER, max_open=3),),
    sources=(
        hs.Source("relay_1", "box", hs.SourceKind.ON_OFF),
        hs.Source("relay_2", "box", hs.SourceKind.ON_OFF),
    ),
    rooms=(hs.Room("kitchen", hs.HeatingType.FLOOR, {"relay_1": 0.6, "relay_2": 0.4}),),
)
problems = hs.find_problems(house)  # empty when the house can be used
```

## Running it

```python
control = hs.HeatingControl(house)

# Every few seconds, and with step=True once every settings.step (15 minutes):
result = control.update(
    hs.Reading(
        rooms={"kitchen": hs.RoomReading(temperature=21.3, setpoint=22.0)},
        sources={"relay_1": hs.SourceReading(on=False)},
        producer=hs.ProducerReading(online=True, heating=True, pump_on=True),
        prices=[1.9, 1.7, 1.4, 1.2],
        slot_hours=1.0,
    ),
    seconds=5.0,
    step=True,
)
result.sources["relay_1"].value  # 1.0 is on, 0.0 is off
result.pumps  # whether each circuit's own pump should run
```

`control.to_dict()` is everything it remembers as JSON-ready data, and `control.restore(data)`
takes it over after a restart. `control.set_house(house)` takes over a changed house; what is not
changed keeps what it remembers.

## What a step does

1. **The wish.** Each room has a PI controller: `kp * error + i_term`, from 0 to 1. The integral
   term moves slower while the room is held off its wish.
2. **The price.** What heat costs now is compared with the average of the coming hours. Dear heat
   is put off and cheap heat taken ahead, less and less towards the edge of the comfort band. An
   account of what was moved pulls the wish back again.
3. **The allocation.** Rooms share sources, so the openings are found together, by least squares:

   ```
   sum over rooms: priority * (wish - heat)^2
   + sum over rooms: priority * evenness * spread of its sources
   + min_open_weight * max(0, min_open - open)^2     taker relays
   + max_open_weight * max(0, open - max_open)^2     relays of one circuit
   ```

   The two last lines are pressures and no guarantee.
4. **The relays.** An opening is the share of the time a relay is on within its window. Relays
   that share a room take turns, and overlap when the room needs more than one.

## What holds between the steps

- **Sleep** locks a room's valves on the integral term from the moment somebody sleeps there. Far
  from the setpoint they are corrected, at most once an hour.
- **Blocking** closes the hydronic sources while the producer's pump stands still, and pauses
  their integral terms, price accounts and look-backs.
- **Relief** opens the valves of the relief circuits for a short time when the producer makes heat
  and too few taker relays are open with their pump running.
- **The circuit pump** starts a while after the first relay opens and stops a while after the last
  one closes.

When several hold at once, the first in the list decides:

| Valve | Relay |
|---|---|
| Room not included: regulates itself | Mode fixed or closed |
| Mode fixed or closed | Blocked: closed |
| Sleep | A room without a temperature: closed |
| Room without a temperature: regulates itself | Three failed allocations: closed |
| Blocked: closed | The relays chosen in the step |
| Three failed allocations: closed | |
| Relief: open (also over failed allocations) | |
| The allocation | |

## Trying settings

`python examples/simulate.py` runs an invented house through some winter days and prints how warm
the rooms were, what their heat cost and how many relays were open.

## Development

```
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && mypy
```

`CLAUDE.md` has the rules for the code, `DEVLOG.md` the versions, `DEVELOPMENT.md` what is open.
