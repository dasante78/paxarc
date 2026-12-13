# Can AI review catch automation that rules miss?

This is an offline defensive experiment with 12 fictional final requests. It models what an app might observe from a person, a scheduled job or an AI assistant. No autonomous attacker ran. No request targeted a service. A local language model served as a reviewer.

**The distinction that matters** — Request rules can block immediately. A model that sees a recorded response can tell a human about a concern. It cannot prevent that response or change permissions. Check permissions for each request in the application. See the [OWASP authorization guide](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html).

## What happened

The [recorded results](automation-local.json) come from [this runnable example](../paxarc/automation_bench.py). Six final events warrant investigation and six are routine according to the fictional operator. A review label is separate from a decision to block. Even an approved import can exceed a configured limit.

| Review method | Flagged of 6 concerns | Missed | Routine flags of 6 |
| --- | ---: | ---: | ---: |
| Request rules | 3 | 3 | 2 |
| Three-nearest-neighbors classifier | 4 | 2 | 1 |
| Local Qwen, basic fields | 2 | 4 | 1 |
| Local Qwen, extra context | 3 | 3 | 1 |
| Rules and classifier | 5 | 1 | 3 |
| Rules and Qwen with context | 3 | 3 | 2 |
| Rules, classifier and Qwen with context | 5 | 1 | 3 |

Only the rules enforced limits. They stopped five final requests, including a returning user and a permitted import. The classifier surfaced an unapproved bulk report that had already received 200. It also flagged an approved summary. Adding Qwen to the rules and classifier brought no additional detections in this small run.

In the last pair, two jobs have the same counts, schedule and workflow history. One serves an approved purpose and one does not. None of the checks distinguished them. The app needs to check the job's actual permission and scope. A model cannot recover missing facts from identical inputs.

## Reproduce locally

Run from the public checkout with Python 3.11 or newer. The default command exercises the rules and example ML classifier without networking. The test replays the saved model labels and simulates an outage.

```sh
python -m paxarc.automation_bench
python -m pytest -q tests/test_automation_bench.py
```

For fresh model output, use an installed copy of qwen2.5:1.5b. In a dedicated terminal run the local model server with cloud features disabled.

```sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:18539 ollama serve
```

Check the startup message and use a second terminal to run the fixed set of 24 local classifications. Stop the dedicated server with Ctrl+C when finished.

```sh
python -m paxarc.automation_bench --local-qwen > local-review.json
```

Recorded December 12, 2026 with Ollama 0.40.16 and Qwen 2.5 1.5B (local model ID 65ec06548149). The client uses structured labels, temperature zero and seed 27. One pass in fixed order. The fingerprint covers the cases, training set and prompt. Pair timings include two model calls and the classifier after the app response. They cannot estimate customer latency, throughput or hosting cost. Other machines and model builds can produce different results.

## Why this is a limited test

- Each example uses a fresh in-memory ASGI app and guard in Enforce mode with 120 requests and five access failures per 60 seconds. All requests arrive within the same simulated second. The app supplies any explicit permission denial. Only the final request is queued and counted. The recorder suppresses logging.
- The [review queue](../docs/inbox.md) includes ordinary events here. Its normal default queues flagged events only. Run the queue from your own worker. To find concerns beyond rule matches, choose which ordinary events may be reviewed and set capacity and data limits.
- The ML example uses three nearest neighbors on 12 separate hand-written training rows with Euclidean distance over distinct records divided by 100, scheduled status and new workflow status. It is a replaceable example. No production model is trained or bundled.
- The same language model sees five fields (requests, failures, status, counting period and separate-path indicator), then those fields plus the three contextual features. The fixture provides those features. The app must supply them in real deployments. Labels, titles, purpose, identities and message contents are withheld.
- A combined check flags an event if any included check marks it suspicious. No reviewer cancels a rule match. An uncertain answer alone counts as no flag. The live command rejects incomplete runs. CI verifies the recorded labels and measures the effect of a simulated unavailable reviewer separately.
- The pairs are intentionally selected and correlated. The training and test examples were authored together, without an independent holdout. These counts cannot establish attack detection rates or identify whether a caller is an AI.

## Next experiments, in order

| Question | Safe experiment | Evidence to publish |
| --- | --- | --- |
| Does the app enforce access correctly? | Use an isolated in-memory permission simulator with fictional accounts and files. Compare approved access, revoked access, role changes, expired delegation and unrelated users sharing a network. Use independent expected permissions. | Unauthorized responses that returned data, mistaken denials, and which component made each decision. Require zero unauthorized disclosures in the fixture. |
| Can an AI reviewer add value beyond rules? | Freeze a separate hidden set of labeled histories. Include matching approval and denial pairs. Compare rules, ML, decision models, chat models and combinations with identical input fields. Add context one field at a time. | Incremental true and false flags, misses, uncertain results, repeated-run agreement and uncertainty intervals by workflow. |
| Can a live review keep up? | Replay timestamped fictional events through a bounded queue. Compare flagged-only with sampled ordinary events. Simulate slow, missing and invalid model responses. | Time to first alert, p50/p95/p99 response overhead, review lag, dropped events and cost per 1,000 events. Verify that responses and authorization stay unchanged during outages. |
| Is any automatic intervention justified? | First record hypothetical interventions for human evaluation. Test expiry, recovery and rollback with synthetic sessions. Keep permission checks authoritative and require explicit operator approval for any policy change. | Incorrect lockouts, recovery time, reviewer agreement and missed incidents. Publish results before proposing an enforcement integration. |

For varied AI-authored cases, have a model write fictional event summaries with a constrained schema and no tools or network access. A separate reviewer supplies expected labels. Freeze and deduplicate fixtures before scoring. Do not connect the generator to live targets or use customer payloads.
