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
| `TypeSettings` | How many hours a heating type plans ahead, and how many it looks back |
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
result.sources["relay_1"].plan  # the same for every quarter of the hours ahead
result.pumps  # whether each circuit's own pump should run
```

`control.to_dict()` is everything it remembers as JSON-ready data, and `control.restore(data)`
takes it over after a restart. `control.set_house(house)` takes over a changed house; what is not
changed keeps what it remembers.

## What a step does

1. **The wish.** Each room has a PI controller: `kp * error + i_term`, from 0 to 1. The integral
   term moves slower while the room does not get its wish.
2. **The plan.** The wish is the share of full heat a room should get over the hours it looks back
   and the hours it plans ahead, together. What was given in the hours back is fixed. With a wish
   of 20 %, 8 hours back and 8 ahead, a room should get 3.2 hours of heat: if it has had 2, the
   plan gives it 1.2, and if it has had 4, none.

   That amount is given, and nothing below changes it. A room only gets another one when its own
   cannot be done, and then the nearest there is: when it misses more than there are hours for,
   when rooms that share a source need different amounts and meet by priority, and because a relay
   is on for whole quarters.

   What is left to decide is when. The hours ahead are cut into quarters, and one plan is made for
   all sources at once. It gives the rooms their amounts and makes this sum over the hours ahead
   as small as possible:

   ```
   sum over rooms: priority * balance^2                       hours of heat above or below the wish
   + sum over rooms: priority * evenness * lead^2             hours each of its sources is ahead
   + price_weight * sum over rooms: cost * heat
   + min_open_weight * max(0, min_open - open)^2              taker relays
   + max_open_weight * max(0, open - max_open)^2              relays of one circuit
   + switch_weight * (2 * relays that close + squared moves of the valves)
   ```

   All of the sum is weighed together. The limits are pressures and no guarantee.
   A relay's two switches are counted when it closes, so a cold room never waits for its heat.
3. **Now.** The first quarter of the plan is carried out, and the whole plan is made anew at the
   next step. So `plan` says what will happen if nothing changes.

The cost of heat in a quarter is what it costs more than in the cheapest one, compared with the
average price. So the price moves heat to other hours, and neither gives a room heat it does not
ask for nor keeps any from it. Relays that share a room take turns when one at a time is enough,
because that keeps the balance closest to zero.

## What holds between the steps

- **Sleep** locks a room's valves on the integral term from the moment somebody sleeps there. Far
  from the setpoint they are corrected, at most once an hour.
- **Blocking** closes the hydronic sources while the producer's pump stands still, and pauses
  their integral terms and look-backs.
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
| Room without a temperature: regulates itself | Three failed plans: closed |
| Blocked: closed | The plan |
| Three failed plans: closed | |
| Relief: open (also over failed plans) | |
| The plan | |

## Trying settings

`python examples/simulate.py` runs an invented house through some winter days and prints how warm
the rooms were, what their heat cost and how many relays were open.

## Development

```
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && mypy
```

`CLAUDE.md` has the rules for the code, `DEVLOG.md` the versions, `DEVELOPMENT.md` what is open.
