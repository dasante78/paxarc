# Local SQLite review inbox

Use `paxarc.durable.SQLiteInbox` when a review needs to survive a process
restart on one machine. It uses Python's standard SQLite library. You choose
the file, fields, worker schedule and reviewers. Opening the inbox and
submitting an event never invoke a reviewer.

## Try a local worker

This example uses a temporary private directory, a synthetic event and the
offline statistics reviewer. The second instance simulates a worker opening
the same file after a restart.

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from paxarc import Event, Pipeline, Stage, Statistics
from paxarc.durable import SQLiteInbox

pipeline = Pipeline((Stage("1", "volume", Statistics()),))

async def run_batch(worker):
    return await worker.drain(pipeline, limit=8)

with TemporaryDirectory() as directory:
    path = Path(directory) / "review.sqlite"
    producer = SQLiteInbox(path)
    assert producer.submit(Event(1, "example", "*", 429, 100, 0, "rate_limit", "block"))
    worker = SQLiteInbox(path)
    batch = asyncio.run(run_batch(worker))
    assert [f.label for f in batch[0]] == ["suspicious", "suspicious"]
    assert worker.pending == 0 and worker.results() == batch
```

For an application, keep the database in a dedicated private directory on
local persistent storage. Pass `inbox=producer` to the guard, as in the
[HTTP example](inbox.md). Run bounded batches on your own schedule in a
separate worker. In an existing event loop use `await run_batch(worker)`.
Reuse the [pipeline](pipeline.md) for its per-instance call limit. The
worker needs read and write access to the file and its directory.

## What can reach disk or a reviewer

- Each job contains counts, status, policy window, a sensitive-route boolean,
  a fixed guard reason code and scheduling metadata. Unknown reasons become
  `unknown_reason`. Actor, route, event timestamp, action and logged event
  signals are omitted.
- Custom values default to none. To store a fact, declare a [signal](signals.md)
  with a local or permitted remote destination and include its name in
  `persist_fields=("batch",)` on the producer. Use the same tuple on the
  worker. The worker can narrow the selection. Each reviewer sees only the
  fields permitted for its destination. Log-only fields never enter the file.
  Keep names, values and reviewer source identifiers free of sensitive data.
- A pipeline containing any remote stage requires `allow_remote=True` on
  the worker. Otherwise drain raises before claiming a job. Such a pipeline
  skips jobs submitted without `allow_remote=True` on the producer, even if
  only core counts would be sent. Use a local pipeline for those jobs.
  Verify custom reviewers yourself. Python callbacks can perform I/O even
  if declared local.
- A successful final commit replaces the input with [findings](findings.md)
  and the original expiry. Findings include reviewer identifiers, labels and
  evidence codes. The built-in pipeline omits prompts, raw responses, exception
  text and custom values. `results(limit=32)` returns tuples of findings,
  newest completion first, without consuming them.
- On POSIX new files use mode 0600. Existing files must be regular, owned
  by the current user and inaccessible to group and others. Use a trusted
  directory with mode 0700 or equivalent ACLs. Protect the database, journals
  and backups. SQLite stores plaintext. Expiry deletes records on access and
  cannot guarantee physical erasure. Schedule `prune()` during idle periods.

## Delivery and limits

Use consistent configuration across processes. Durations are integer seconds
on the host wall clock. Clock changes can affect leases and retention.

| Setting | Default | Meaning |
| --- | --- | --- |
| `flagged_only` | `True` | Exclude normal events. Resets are always ignored. |
| `max_pending` | 256 | 1–10,000 queued, delayed and leased jobs combined. Reject new arrivals when full. |
| `max_results` | 256 | 1–10,000 terminal reviews. Evict oldest completions on insert. |
| `retention_seconds` | 86400 | 1–2,592,000 from submission, including review time. |
| `lease_seconds` | 120 | 1–86,400 per claim. Allow more than the entire pipeline wait and scheduling overhead. |
| `max_attempts` | 1 | 1–10 claims per job. Increase explicitly to permit retries and crash recovery after a claim. |
| `backoff_seconds` | 5 | 1–3,600 initial delay. Doubles after each failed attempt up to one hour. |

`submit` returns true on insertion. `pending` includes active leases and
delayed jobs. The persistent `dropped` counter covers overflow, expired
inputs and abandoned final attempts. Ignored events and result eviction
do not count. Submission uses synchronous disk I/O with a 250 ms contention budget shared between a per-path, first-in-first-out queue inside the process and SQLite's lock wait across processes. Filesystem latency can add more. Storage errors propagate to direct
callers. The guard isolates enqueue errors and logs a generic warning.

Each `drain` attempts up to `limit` eligible jobs (default 32, range 1–10,000)
in submission order and returns only terminal commits in completion order.
A worker claims one job per transaction and releases the database lock before
review. It can only commit with its current, unexpired lease token. Crashes,
cancellation and failed writes can leave a lease outstanding. After expiry
another drain may reclaim the job if attempts remain. Otherwise it is dropped.

Any unavailable reviewer triggers a delayed **whole pipeline** retry if
attempts remain. The final attempt keeps its findings even on unavailability.
Guard-only unavailability never triggers retry. If the job expires first,
no findings are stored. A timeout cannot stop a synchronous call. Repeated
calls, overlapping workers and duplicate provider charges are possible.
Use trusted, repeatable reviewers and explicit transport and spend limits.
There is no distributed scheduler, exactly-once delivery or policy change.

## Verification and recovery

Local checkpoint, 2026-12-12, based on Python revision `6b3f863`. Run
`python -m pytest -q tests/test_durable.py tests/test_inbox.py tests/test_pipeline.py`
from the engine checkout. All 62 tests passed, including the 21
[durable cases](../tests/test_durable.py) for restarts, rollback, permissions,
contention, expiry and stale workers. No live provider or deployment was
used. Before deployment, measure synchronous submission latency and lock
contention on the target disk with synthetic traffic.

Set `create=False` on worker instances to require an existing Paxarc database. A missing path fails before creating a file. A blank database cannot be initialized this way. See [the worker command](worker.md) for bounded local processing.
