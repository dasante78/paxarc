# Reviewing events with a pipeline

Run reviews after the guard records an event. A pipeline returns a tuple of
[findings](findings.md) in configuration order. It has no enforcement or
notification interface. This example uses synthetic data and runs locally.

```python
import asyncio

from paxarc.engine import Event
from paxarc.pipeline import Pipeline, Stage
from paxarc.review import Statistics
from paxarc.signals import Signal, SignalSchema


class BatchCheck:
    def analyze(self, signals, prompt):
        return "normal" if signals.get("scheduled_batch") else "uncertain"


pipeline = Pipeline((
    Stage("1", "volume", Statistics()),
    Stage("1.5", "schedule", BatchCheck(), when="flagged"),
))
event = Event(1, "example", "*", 200, 90, 0, "normal", "allow")
schema = SignalSchema((Signal("scheduled_batch", "bool"),))
findings = asyncio.run(pipeline.run(
    event, schema=schema, values={"scheduled_batch": True}, window=60
))
assert [f.label for f in findings] == ["normal", "suspicious", "normal"]
```

The guard recorded a normal request. The volume check flagged the burst,
so the second reviewer checked the schedule. Both opinions remain visible.
Within an existing event loop use `await pipeline.run(...)`. For background
review, pass a [ReviewInbox](../paxarc/inbox.py) to the guard and call
`await inbox.drain(pipeline)` from a separate application task.

## Routing

Layer `0` always comes first. It reports the recorded guard reason without
rerunning the policy. `normal` stays normal. `auth_failure`, `auth_limit`,
`rate_limit` and `ownership` yield `suspicious`. An unknown reason yields
`unavailable`. A `reset` skips the guard finding and all reviewers.

Configure a tuple of 0–16 stages. Use the layer strings `1`, `1.5`, `2`, `3`
or `4`, a stable source identifier, a trusted synchronous model with
`analyze(signals, prompt)` and an optional prompt of 1–4096 characters.
The layer identifies the source's role. All stages review one event.
The tuple determines execution order and priority for the call budget.

| Stage condition | `strategy="cascade"` (default) | `strategy="parallel"` |
| --- | --- | --- |
| `when="always"` (default) | Run regardless of earlier labels | Run independently |
| `when="flagged"` | Run if the guard or any previous reviewer reported `suspicious` | Run if the guard reported `suspicious` |
| `when="uncertain"` | Run if the latest non-skipped finding is exactly `uncertain` | Checks the guard only, so currently always skips |

A reviewer can return the exact strings `normal`, `suspicious` or `uncertain`.
An exception, invalid response, timeout or lack of worker capacity yields
`unavailable` with a fixed evidence code. A condition mismatch or depleted
budget yields `skipped`. Failure alone never triggers an uncertainty fallback.
Use `strategy="parallel"` to compare independent opinions on the same event.
Results stay in tuple order even if reviewers finish in a different order.

## Data permissions

Each attempted reviewer gets a fresh dictionary with `requests`, `failures`,
`status`, `sensitive` (a boolean) and `window` (1–3600 seconds, default 60).
Pass the actual guard window. No actor, path, raw event, logged `event.signals`
or previous model output is included. Supply custom `values` separately with
a [SignalSchema](signals.md). Invalid values raise before any model runs.
Each stage receives only the additional fields allowed by
`schema.project(values, stage.destination)`.

The default destination is `local`. Use `destination="remote"` for any
network reviewer, including loopback. The pipeline checks this for
`ChatModel` and adapters declaring `remote_required = True`. Custom Python
reviewers are trusted code. Review their handling of data and keep sensitive
values out of prompts, source identifiers and custom fields.

## Resource limits

- `max_calls` (default 4, range 0–16) limits eligible attempts per event.
  Every attempted review consumes one slot in this budget, including failures.
  The same setting bounds simultaneous reviewer calls across runs sharing
  this pipeline instance. Busy pipelines report `unavailable` with evidence
  `capacity` immediately. Reuse the same instance across runs.
- `timeout` (default 2 seconds, positive and at most 60) bounds the async
  wait **per attempt**. Cascade waits can add up to `max_calls * timeout`
  plus scheduling overhead. Parallel waits overlap.
- Each call uses a daemon thread. Timing out or cancelling the wait discards
  late results. The underlying operation can continue and holds its worker
  slot until it exits. A stuck reviewer can permanently occupy a slot.
  Configure transport timeouts, provider spending limits and thread-safe
  adapters separately. The pipeline only counts calls to `analyze`.
