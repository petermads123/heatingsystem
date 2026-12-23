---
name: testing
description: What to test after a code change, how much, and how to run the checks. Use when writing or changing code under src/, before handing tests to the test-writer agent, and when deciding whether a change needs tests at all.
---

# Testing

The suite is kept small on purpose. Tests are there to catch logic mistakes, not to prove every
input was thought of.

## What to test

| Write a test for | Don't write one for |
|---|---|
| Each behaviour a caller relies on: the control law, anti-windup, the duty cycle, the allocation | Exhaustive edge sweeps, boundary matrices, every malformed input |
| A bug that was fixed: one test that fails without the fix | Purity, idempotency and "never throws" probes, unless a bug proved one matters |
| A contract between two parts: a snapshot round trip, a `Room` behaving like a `PIController` | A private helper that a public test already covers |
| A refusal a caller sees: one per kind of refusal | The same validation again for every class that uses `_validation` |

A change usually gets **one to five tests**, a new module one per public behaviour. Use
`parametrize` for a few telling inputs of one assertion, never to sweep a matrix. Documentation,
Claude's own files and a refactor that the suite already covers need none.

## Writing them

Write them yourself, or give the `test-writer` agent the changed modules and the behaviours to
prove. Tests go in `tests/test_<module>.py`, and a name says what the test proves:
`test_integral_holds_while_saturated`, not `test_update_2`.

Expected values come from the docstrings or a hand calculation, never from running the code and
copying what it returned.

If a test fails, either the code is wrong or the behaviour changed on purpose, and then the test
changes with it. Never weaken a test to make a change pass. Delete one that no longer describes
wanted behaviour or only duplicates another.

## Running them

The whole suite takes a few seconds, so run all of it, or let the `test-runner` agent do it:

```
pytest
ruff check .
ruff format --check .
mypy
```
