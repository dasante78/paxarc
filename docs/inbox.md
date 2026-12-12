# From an HTTP response to a review

Connect an inbox to a Python guard. The default inbox queues only flagged or denied events. It never starts a reviewer itself. Run this example with the FastAPI and test extras installed.

```python
import asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from paxarc import Pipeline, Policy, ReviewInbox, Signal, SignalSchema, Stage, Statistics, protect

app = FastAPI()
inbox = ReviewInbox(max_pending=256)
guard = protect(
    app, Policy(limit=1), inbox=inbox,
    signal_schema=SignalSchema((Signal("batch", "bool"),)),
    signal_provider=lambda scope: {"batch": False},  # synthetic application fact
)
@app.get("/example")
def example():
    return {"ok": True}

with TestClient(app) as client:
    assert client.get("/example").status_code == 200
    assert client.get("/example").status_code == 200

assert guard.events[-1].action == "would_block"
pipeline = Pipeline((Stage("1", "volume", Statistics()),))
reviews = asyncio.run(inbox.drain(pipeline, limit=10))
assert [f.label for f in reviews[0]] == ["suspicious", "normal"]
```

In a running async app call `await inbox.drain(pipeline)` in a separate worker task in the same process. Reuse the pipeline to maintain its concurrency bound. Supply your own schedule. The default drain takes at most 32 records and returns one tuple of findings per record in FIFO order. The example shows how a statistical reviewer can disagree with the guard. Neither finding changes what the app returned.

- Supply a synchronous, fast signal provider alongside the schema. It sees the same normalized scope as the identity hook, at response time. Invalid mappings or provider exceptions discard all custom values for this event. Only fields explicitly marked log reach event history, warnings and sinks. Legacy events without signals load with an empty mapping.
- The inbox removes actor and path information, retaining the sensitive flag and approved local or remote values. The pipeline filters each destination again. Trusted callbacks are ordinary application code. You must check their data handling.
- Set `flagged_only=False` to include ordinary responses for independent scoring. Reset events never enter the inbox. Resetting a guard clears counters and preserves queued observations.
- Capacity ranges from 1 to 10,000. Monitor `pending` and `dropped`. Overflow drops new entries. A drain removes each entry before attempting a review. Cancellation, exceptions or restarts can lose records. There is no persistence, retry or automatic provider call.

See [pipeline conditions](pipeline.md), [Jev](decision.md) and [integration tests](../tests/test_inbox.py).
