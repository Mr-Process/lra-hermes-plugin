---
name: run-an-lra-mission
description: >-
  Hand a long, multi-step coding task to Long-Running Agents (LRA) instead of doing it inline:
  start a durable mission, then poll its checklist until it is done.
---

# Run an LRA mission

Use this when a task is longer than a chat can hold: many files, many steps, or work that
should survive a restart. LRA externalizes progress into a git workspace and only marks a
checklist item done when real tests/lint/build pass.

## Steps

1. Call `lra_mission_start` with a `task` that states the goal *and* how done is measured
   (e.g. "add JWT auth to the FastAPI app; `pytest` and `ruff check` pass"). Pass a `workdir`
   only when the mission must operate on an existing checkout.
2. Keep the returned `handle`. Tell the user it is running in the background — do not block.
3. Call `lra_mission_status` with the handle to see `checklist.items_done/items_total`, the
   active item and the log tail. Poll it when the user asks, not in a loop.
4. If the user wants it stopped, call `lra_mission_stop`. Work already committed to the
   mission's git workspace is kept.

## Rules

- Never claim an item is done from `lra_mission_status` alone if the log shows a failed
  verification; report the failing check.
- A mission that stopped without completing is a normal outcome: report `stopped_reason` and
  the checklist state instead of restarting it silently.
- `LRA_MODEL_BACKEND=stub` produces a deterministic test double. Never present a stub run as
  real agent work.
