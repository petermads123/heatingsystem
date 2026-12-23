# Devlog

One short entry per version, newest first: what changed and why. `/ship` adds it when a change
raises the version.

## 2.0.0 — 2026-12-23

A new package, written from scratch. Nothing from 1.x is left, and no 1.x snapshot can be read.

`HeatingControl` runs a whole house instead of one controller per room: a PI controller per room,
prices for the coming hours, one allocation across rooms and sources, relays that take turns, and
the guards for sleep, a still producer, relief and the circuits' pumps. A house is plain data that
`find_problems` checks, so it can be edited on a page and taken over while running.
