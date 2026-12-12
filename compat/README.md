# PaxBench compatibility fixtures

[`cases.json`](cases.json) records the responses and guard events produced by
the Python ASGI middleware for [nine synthetic sequences](../paxarc/runtime_bench.py).
Each sequence runs in `monitor`, `alert` and `protect` mode. The 27 cases expand
to 1,851 requests. All replay happens in memory with a synthetic clock.
Only the fixture labels `reader` and `editor` identify users. The export omits
actor hashes, timestamps and machine-specific timing data.

## Check or regenerate

From the Python repository root with Python 3.11 or newer, run

```sh
python -m compat.export --check
python -m pytest tests/test_compat.py
```

`--check` returns 1 for a missing or stale file and leaves the checkout untouched.
After an intentional change, run `python -m compat.export` and inspect the
diff for `compat/cases.json` before updating any downstream copies. The exporter
checks each response against PaxBench's independent expectations and verifies
that every compressed run expands to the observed results. Review failures
before replacing the reference.

## Replay version 1

1. Require `version` equal to 1. Read the shared `policy`. The request limit
   is 120, the failure threshold is 5 and the fixed window lasts 60 seconds.
   Each user has a separate bucket for each exact path in `sensitive`
   (here `/billing`) and a shared bucket for all other paths.
2. For each entry in `cases`, start with empty state and apply its `mode`.
   Use the pair `name` and `mode` to identify failures.
3. Process `steps` in order. Execute each `request` exactly `repeat` times
   with the clock set to `second`, the absolute time in seconds within the
   case. Keep state across repetitions and steps. Pass `path`, use `user`
   as the trusted principal and return `denied` from the ownership check.
   If called, the stub application returns `request.status`.
4. Compare each result with `expect`. For zero-based repetition index `i`
   within this step, calculate the two expected counters as follows.

```text
requests = expect.requests + i * increment.requests
failures = expect.failures + i * increment.failures
```

Both counters refer to the active bucket after this response. For example,
the five sign-in failures start at one request and one failure and end
at five of each. All other fields stay constant within the run.

| Expected field | Observation |
| --- | --- |
| `action` | Event action, one of `allow`, `flag`, `would_block`, `block` |
| `reason` | Event reason, one of `normal`, `auth_failure`, `auth_limit`, `rate_limit`, `ownership` |
| `status` | HTTP response status, which must also match the event status |
| `called` | Whether the stub application ran |
| `retry` | Integer seconds in the HTTP `Retry-After` header, or 0 when absent |

For example, request 121 at second 12 returns 429 with a 48-second retry
in `protect`. In the other modes the app runs, the guard records
`would_block` and the response has no retry header. At second 60 the
window starts over with one request. These fixtures cover sequential
middleware behavior. They omit concurrency, performance and log delivery.

## Replay a downloaded stack

Save a recipe from Specs as `paxarc-recipe.json` in the repository root. Both commands accept the same file. Omit the filename to try the bundled two-stage recipe.

```sh
python -m compat.replay paxarc-recipe.json
node sdk/js/replay.js paxarc-recipe.json
python -m compat.replay --all | node sdk/js/replay.js --check
```

The final command checks all 16 recipe settings across three events, including the optional fixed reasoning response. No SDK package installation is needed for this particular Node script in a checkout. The examples never load a network client. The [recipe guide](../docs/recipes.md) explains how trusted application code supplies the reviewers. See also [advisory compatibility](ADVISORY.md).
