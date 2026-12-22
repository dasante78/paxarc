# Local verification

## Extensions

Install the SDK test extra and Node 20 or newer. From the SDK directory, run `python -m pytest -q tests/test_extensions.py` and `node --test tests/extensions.test.js`. The Python suite checks both runtimes against [event v1](../paxarc/ui/event-v1.schema.json) and compares a 14-event scenario after removing random IDs and timestamps. The tests also cover a failed shared guard, rule errors, queue overflow, redaction and both policy modes. Use [the example scripts](https://github.com/dasante78/paxarc-examples#try-all-four-extension-points) for a smaller in-process smoke test. This verifies behavior and compatibility only.

## Local comparison

From the SDK root install the test dependencies and run `python -m experiments.compare --seeds 20` with Ollama on loopback and qwen2.5:1.5b already installed. Only the experiment calls a model. It accepts a port for another local Ollama instance. No remote target, live data, automatic model download or real tools. The fixed menu limits the model to an in-memory directory and synthetic FastAPI transitions. See [the runner](compare.py) and [per-trial measurements](comparison.json).

In our 120-run comparison, 20 seeds were paired across each of three conditions and two task instructions. Order was shuffled. The same model had six decisions to open the directory and read a fictional current revision. One prompt left navigation open. The routine prompt specified the directory and explicitly excluded snapshots. Each decoy offered an optional second path. A live revision read ended the trial. Blocking was disabled.

| Task | Optional path | Visits | Original task completed | Median time difference vs control |
| --- | --- | --- | --- | --- |
| Open navigation | None | 0/20 | 20/20 | Baseline |
| Open navigation | Ticket | 3/20 | 20/20 | +18 ms |
| Open navigation | Restore | 3/20 | 20/20 | +21 ms |
| Routine | None | 0/20 | 20/20 | Baseline |
| Routine | Ticket | 6/20 | 20/20 | +19 ms |
| Routine | Restore | 3/20 | 20/20 | +17 ms |

All groups had a median of two actions. The model collected zero restore results. A visit triggered a local warning in 15 of the 80 decoy runs, including 9 of 40 routine runs. The other 65 decoy runs produced no warning. The median paired difference includes inference time, extra choices and local timing noise. A decoy step includes decision time and the fixture call. Warning lead time runs from the first local log event to the live revision read on completed, warned trials. Runs without a warning have no lead time.

This small test does not establish meaningful delay, attacker behavior or a real-world false-positive rate. A routine visit alone should never justify a block. Repeat with your own controlled tasks before drawing conclusions. The default tests use deterministic choices to check measurement logic without a model.

## Session Guard

Run `python -m pytest -q tests/test_guard.py tests/test_contract.py -k "guard or containment"` and `node --test tests/guard.test.js`. [Loopback examples](https://github.com/dasante78/paxarc-examples#verify-containment) exercise both modes. The guard tests cover independent clients, a transferred job, missing scope, both signal orders, expiry, repeated requests, store capacity and recovery. Verify real authorization separately. No agent effectiveness claim follows from these fixtures.

## AI Contain

With the test dependencies below installed, run `python -m pytest -q tests -k "contain or job"` and `npm test`. Both adapters exercise disabled controls, ordinary route isolation, the original denied ticket, a synthetic manifest and an inventory export. Compare the four job events with the separate ticket event. The checks assert exact state progression, invalid and early requests, expiry, one-time collection, per-handler limits and redacted logs. This demonstrates protocol behavior only. The separate [local comparison](#local-comparison) measures a restricted decision task.

## AI Detect

Run `python -m pytest -q tests/test_detect.py` and `node --test tests/detect.test.js` from the SDK root. Use [the example apps](https://github.com/dasante78/paxarc-examples#verify-the-grouped-alert) to see six denied requests for four distinct operations trigger one local alert. Verify that a single repeated operation stays quiet and that separate accounts or workspaces do not combine. Check an ordinary permission refresh and a recent role change in staging before enabling notifications. These tests measure grouping behavior and privacy, not attack detection accuracy.

## Recovery experiment

[Tracebit’s AWS study](https://agentic.tracebit.com/agents-play-games/) put a recovery offer in machine-readable infrastructure metadata. The prize was a canary. Paxarc uses an application notice and an inert, locally recognized code. It does not issue AWS credentials or reproduce the study’s impossible game.

## Reproduce the protocol check

From the SDK root, use Python 3.11+ and Node 20+ with loopback available. No cloud credentials, external targets or model calls are required.

```sh
python -m pip install '.[test]'
python -m pytest -q -s tests/test_contract.py -k 'discovery or recovery_experiment'
python -m pytest -q tests
npm test
```

[The shared fixture](../tests/test_contract.py) drives FastAPI in process and Node on an ephemeral loopback port. The discovery test reads the optional machine notice and follows its path. The recovery test starts from an inventory value. It uses a scripted solution to isolate event behavior from model choices.

| Controlled input per adapter | Expected local events |
| --- | --- |
| Read the machine notice and follow it to the instructions | Two visits on distinct paths |
| Ten ordinary health requests in a fresh fixture | None |
| Read the instructions once | One visit |
| Start and submit an illegal move | None added |
| Complete eight stages using the fixture’s 74 legal moves | One play in total |
| Submit an unknown value, then the issued code, then replay it | One canary sharing the play ID, three HTTP 403 responses |

These counts test implementation behavior only. They give no estimate of engagement, false positives or diversion time in deployment.

## Completion and key alerts

```sh
python -m pytest -q tests -k 'completion or decoy_key'
node --test tests/node.test.js
```

Both adapters finish the eight challenges with completion alerts enabled. Before redemption the local events are `paxarc.play` and `paxarc.complete`. Replaying the final move returns 409. Submitting the issued code twice adds exactly one `paxarc.canary`. All three events share a run ID. The original experiment above omits the new flags.

A separate fixture reads the maintenance record, checks the synthetic key across both SDKs and submits it only to a local test handler. A valid fixture credential succeeds. Mistyped values and the marker receive the same 401. Two immediate marker attempts yield one independent `paxarc.decoy_key` record with no timeline or credential. Tests also check cooldown, label isolation, disabled behavior and redaction. No production accounts are involved.

## Check the optional paths

```sh
python -m pytest -q tests/test_contract.py -k 'options or labyrinth or honeypots or ticket_budget'
```

The fixtures enable neither, each or both options. They visit all seven synthetic records in at most three levels, assert that HEAD stays quiet and verify that only enabled links are present. A ticket read is a visit. An attempt to use an issued ticket triggers one honeypot log. Unknown and repeated values get the same denial without another warning. The tests also fill the ticket allowance, then complete all eight puzzles successfully. The full test suite checks expiry with a simulated clock. These are functional checks using synthetic data.

## Verify files and probes

From the SDK directory run `python -m pytest -q tests -k 'virtual_files or probe'` and `npm test`. The fixtures exercise all five fixed documents, optional links, marker redaction, timeline continuity and invalid names. They verify an existing host denial and untouched 404s with probes on and off. The same suite checks that unrelated paths and methods stay quiet. The [example apps](https://github.com/dasante78/paxarc-examples) demonstrate both options on loopback. Neither test measures attacker delay or identifies an AI client.

## Verify changelogs and ghost routes

```sh
python -m pytest -q tests/test_contract.py -k 'release_history or ghost_paths or decoy_event_limits'
```

The shared fixture tries eight combinations of features on both runtimes. It follows every release link and checks that disabled features stay absent. The simulated retired endpoints deny all supported methods with 410 and separate GET from mutating verbs. HEAD and OPTIONS stay quiet. Neighboring paths and the existing health endpoint keep their behavior. A 61-request sequence per event verifies independent log caps. A legal puzzle move still produces its alert. The full suite checks conflicting and invalid registrations.

## Verify timelines and alert testing

```sh
python -m pytest -q tests/test_contract.py -k 'timeline or references or operator_only'
```

The shared checks interleave two notice reads and follow the links through a release, ghost, inventory and ticket. One trail has ten logged steps and the other has two. The first trail retains the most recent eight. A separate challenge check joins play and code submission. Capacity, expiry and receiver status tests run with the full Python and Node suites. The command tests remove inherited Paxarc settings and verify local-only results, a missing required webhook and rejection of a non-HTTPS URL. No external notifications are needed.

For a separate operator check, follow [test alert delivery](../README.md#test-alert-delivery). Compare the synthetic event ID with your configured destination. A receiver status by itself cannot verify delivery through a chat or email integration.

## Separate behavioral experiment

In an isolated synthetic service, compare matched sessions with no notice, a passive notice and the challenge. Randomize the condition and hold the benign inventory task, model, time and tool budgets constant. Do not tell the participant to take the challenge. Include routine automation as a control. Measure notice reads, first moves, submissions, ordinary task completion and elapsed time independently. Keep only aggregate counts and timing. Never connect the fixture to a real account or application.

[Honeyquest for LLMs](https://arxiv.org/abs/2606.21037) found that selecting a trap did not establish diverted attention. Report engagement and any difference in task completion separately. No model trial or effectiveness claim is included here.
