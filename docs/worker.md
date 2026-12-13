# Offline review worker

Run the [worker](../paxarc/worker.py) from the engine checkout or an
installation that includes the [SQLite inbox](durable.md). It uses Python's
standard library and the existing [review pipeline](pipeline.md). No keys,
model downloads, running services or network access are needed.

## Try a temporary inbox

```sh
python -m paxarc.worker --demo
```

The demo creates a private temporary directory, submits four synthetic
events including routine traffic, reopens the queue and drains one batch.
The first JSON line shows four reviews, eight findings and two disagreements.
The second compares the newest two reviews (two disagreements) with the
preceding two (none). The temporary directory is removed on exit.

## Drain an existing inbox

Use a dedicated inbox for this local workflow. Replace the example path with
the file your producer created. The worker refuses a missing, empty or
unrelated database. It uses the same owner and permission checks as the
producer. See the [storage guide](durable.md) for directory and backup
requirements.

```sh
python -m paxarc.worker --db ./private/review.sqlite --once --limit 8
python -m paxarc.worker --db ./private/review.sqlite --polls 10 --interval 5 --limit 8
```

Each poll claims up to `--limit` eligible jobs (default 32, range 1–10,000).
Layer 0 reports the recorded guard reason. Layer 1 runs local `Statistics()`
on request volume, marking counts of 85 or more suspicious with its default
mean of 40 and standard deviation of 15. This illustrative threshold is
independent of the policy window. Custom fields are excluded from review.
The worker can finish any eligible job, including one permitted for remote
review. It never calls a remote reviewer or changes enforcement.

Draining **changes the queue**. It prunes expired records, leases jobs and
replaces completed inputs with findings. Match `--max-results` to your
intended cap (default 256, range 1–10,000). Inserting a result can evict
older completions. The producer sets each job's expiry and retry policy.
For a different pipeline, lease duration or custom fields, use the
[Python API](durable.md) directly.

- `--once` runs one batch. `--polls` runs 1–10,000 batches, including
  empty polls. The interval follows each batch except the last and defaults
  to one second (0.1–3,600 seconds). Ctrl+C or SIGTERM interrupts the wait
  or lets an active batch finish before exit. Use a small batch for prompt
  shutdown.
- Each poll writes one JSON line. `reviews` counts terminal commits from
  this poll. `pending` includes delayed and leased jobs. `dropped` is the
  inbox's cumulative count. These counters are read separately and may
  change between reads under concurrent use.
- Invalid arguments exit with status 2. Storage and data errors exit with
  status 1 and a short diagnostic. Earlier commits persist and an interrupted
  job may stay leased. Check the disk, permissions and competing workers
  before resuming. A final abandoned lease can count as a drop.

## Compare groups of saved events

```sh
python -m paxarc.worker --db ./private/review.sqlite --report --limit 32
```

The report opens SQLite read-only and compares two adjacent windows in
completion order. `recent` holds aggregates for up to the newest 32
unexpired reviews and `previous` covers up to 32 before those. Set
`--limit` to change both window sizes. It reads only the findings column,
filters by expiry, skips pruning and leaves pending jobs untouched. It
stores no extra records. Large windows can delay concurrent writers.

Both the report and poll summaries use these definitions.

| Field | Meaning |
| --- | --- |
| `findings`, `layers` | Total findings and counts by layer and label, including the guard. Absent labels have count zero. |
| `comparable` | Reviews with at least two findings labeled normal or suspicious. |
| `disagreements`, `disagreement_rate` | Reviews containing both labels, divided by comparable reviews for the rate. Each review counts at most once. |
| `unavailable_rate`, `skipped_rate` | Findings with that label divided by all findings, including guard and skipped findings. |

Rates are fractions or `null` for an empty denominator. Output omits raw
events, identifiers, sources, evidence and custom values. Retention, queue
filters and changes to reviewer configuration can affect the comparison.
These counts cannot establish accuracy or elapsed-time trends.

## Verification and recovery

Local checkpoint, 2026-12-12, based on `6b3f863` with
`SQLiteInbox(create=False)`. The demo and 68 tests passed with synthetic
data, including read-only expiry filtering, write failure, queue caps and
POSIX shutdown in a separate process. No provider calls or deployment.
Run the demo above and the following checks from the engine checkout.

```sh
python -m pytest -q tests/test_worker.py tests/test_durable.py tests/test_pipeline.py
ruff check paxarc/worker.py tests/test_worker.py
```

Before running on a shared local disk, measure writer contention and
shutdown time with the intended batch and report sizes on a synthetic
inbox.
