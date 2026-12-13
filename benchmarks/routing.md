# Offline routing benchmark

Run from the Python checkout with Python 3.11 or newer.

```sh
python -m paxarc.routing_bench
python -m pytest -q tests/test_routing_bench.py
```

The first command prints the JSON returned by `paxarc.routing_bench.suite()`.
It exits with status 1 if a regular review is unavailable or the outage check
fails. The tests also check the expected counts. No credentials, network
requests or live models are involved.

## What changes when statistics and a second opinion are added?

| Configuration | Total flags | False positives (of 6) | Misses (of 6) | Stub calls | Unavailable |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rules | 4 | 1 | 3 | 0 | 0 |
| Rules + statistics | 8 | 3 | 1 | 0 | 0 |
| Rules + statistics + stub | 8 | 3 | 1 | 8 | 0 |

All three configurations review the same 12 synthetic snapshots from
[the fixture](../paxarc/routing_bench.py). Six are labeled routine and six
warrant review. Some snapshots have identical counters and opposite labels.
These labels stay outside the pipeline. The sample deliberately exercises
boundaries and cannot estimate production accuracy, model quality or cost.

1. The default policy classifies each snapshot in a 60-second window. The
   [pipeline](../docs/pipeline.md) reads the resulting guard reason.
2. The second configuration also runs `Statistics()` on every snapshot.
   It flags counts of 85 or more. Two additional positives and two routine
   cases cross that threshold without triggering the guard.
3. The third adds a simulated decision model with `when="flagged"`. The stub
   always answers `normal`. The [summary](../docs/findings.md) retains a
   suspicious finding from either earlier stage, so the extra calls leave
   the alert counts unchanged.

`flagged` counts all suspicious summaries, including false positives.
A miss is a positive case without a suspicious summary. `model_calls` counts
actual calls to the stub, including failed calls. It excludes statistical
checks. `unavailable` counts individual unavailable findings across layers.
A skipped stage contributes to neither count.

## Simulated outage

The separate `failure_check` replays an ownership denial. The stub raises
a local exception. The check requires one attempt, a `review_failed` finding
labeled `unavailable`, a suspicious guard finding and summary, and the
original `would_block` action. This extra case is excluded from the table.
