# Policy experiments · policy-1

How many valid sessions does a tighter limit interrupt? Compare two sets of limits in Enforce mode on identical synthetic request histories. Run these from a Python 3.11+ checkout. No server, API keys, user logs or model calls are needed.

```sh
python -m paxarc.cli compare
python -m paxarc.cli compare --base rules-only --candidate 120/4/60 --json
python -m paxarc.cli compare --base 120/5/60 --candidate 120/5/120
python -m paxarc.cli compare --matrix > matrix.json
python -m compat.policies | node compat/policies.mjs
```

Use a profile ID or requests / failures / window in seconds, separated by slashes without spaces. For example, 120/4/60 changes only the failure threshold from the default settings. Try changing just the window next. The default pair changes two thresholds at once.

| Goal for final request | Cases | Default limits (120/5/60) | Stricter limits (100/4/60) | Newly stopped | Newly passed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reach the app | 128 | 22 | 32 | 10 | 0 |
| Stop at the guard | 92 | 24 | 31 | 7 | 0 |

For example, `renew-4-10` is a valid session ten seconds after four failures. With default limits, Paxarc lets the app answer 200. With stricter limits, Paxarc returns 429 and a 50-second Retry-After. Both policies miss many business goals. A counter cannot see whether a client has retired or which plan covers a sync. A pass means the application ran, even if it returned 401 or 403. The application still owns authorization.

## Experimental design

[Case definitions and evaluator](../paxarc/compare.py) · [Regression tests](../tests/test_compare.py) · [Node check](../compat/policies.mjs)

Each case starts with an empty guard and a simulated clock. Warmup requests arrive sequentially at second zero. All requests are attempted on schedule even after a block. Only the last response is scored. We record whether the app ran, HTTP status, action, reason and the actual Retry-After header in seconds (zero if absent). Changed reasons or waits also appear in the report even when the number of stops stays constant. We replace only the event sink for this in-memory replay. There is no measurement of logging cost, concurrency or network latency.

| Cases | Business requirement and controls |
| ---: | --- |
| 96 | After 1–8 failed sign-ins, let a renewed session through and stop a retired client's retries. Check at 10, 30, 59, 60, 119 and 120 seconds. Same observable history, opposite goals. |
| 96 | Compare a Starter sync with an 80-request allowance and a Team sync with 300, both over five minutes. Test 12 counts around six thresholds at 15, 59, 60 and 120 seconds. These are fictional plan requirements. |
| 8 | Two colleagues share an address. Allow the second account. Compare trusted account keys with peer fallback after 3, 4, 5 or 8 failures. |
| 8 | Allow a document read after session failures. Compare shared counters with an isolated session path. |
| 8 | Allow recovery after repeated application 403 or 503 responses. |
| 4 | Stop explicit application-supplied denials, including when failure limits also apply. |

These deliberately overlapping, boundary-heavy examples have no estimated real-world frequencies. Counts describe this suite only. They cannot estimate customer impact, security coverage or a best policy. The older 1,300-snapshot study measures flagging separately.

## Reproduction and validation

The matrix evaluates 80, 100 and 120 requests × 3, 4 and 5 failures × 30, 60 and 120 seconds. Eight profiles map to six distinct triples. Three of those triples extend the grid. The result is 30 unique settings with 220 final decisions each. Each setting runs 12,261 requests including warmups. The separate Preview result for `renew-5-10` powers the homepage.

In the matrix, `observations[runs[i].indices[j]]` is the final result for configuration i and case j. The workload digest covers full schedules and targets. Pytest pins a second digest over the entire matrix and checks independent boundary expectations. CI compares each Python ASGI final outcome with the Node core on the same inputs. The Node check exercises decisions without an HTTP adapter. Both engines can agree and still miss the business goal. When changing the fixture or semantics, review the changed cases, version the suite and update the reference, site and documentation together.
