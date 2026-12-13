# Engineering record

## 2026-12-12 • alpha development

Baseline 4344843. Keep enforcement in deterministic owner-controlled code. Python is the reference implementation. Only compare equivalent cases across languages. Treat all examples as synthetic.

| Workstream | Artifact | Verification |
|---|---|---|
| Typed inputs | docs/signals.md | Destination data isolation and schema failures |
| Structured findings | docs/findings.md | Validation and conservative summaries |
| Web frameworks | docs/adapters.md | Native clients and streaming behavior |

The implementation started with the input contract and a shared response recorder for ASGI and WSGI. Flask, Django and httpx2 were installed into an isolated development environment. No dependency is required by the core engine for hosted inference.

### Reference and handoff

The adapters passed the first 18 engine and framework tests. The compatibility exporter recorded 1,851 response observations in 27 synthetic scenarios. The first 110 Python tests passed before integration of the router tests. See [replay instructions](compat/README.md). Added ReviewInbox to transfer minimized records to explicit Python review. Reserved path alongside route to avoid accidental collisions. JavaScript uses the frozen reference cases.

### Advisory review

- Added the [inbox](docs/inbox.md), [pipeline](docs/pipeline.md) and [Jev adapter](docs/decision.md). Filtering tests run through actual FastAPI requests. Provider tests include an optional installed SDK decoding a simulated HTTP response. No external inference was used.
- Added version 1.0 to events, with defaults for older demo records. Preserved Python event hashing and copied custom signals for event sinks to prevent mutation of guard history.
- Added the [12-case routing experiment](benchmarks/routing.md), including conflicting labels and a failed reviewer. Statistics found two extra positives and incorrectly flagged two extra routine cases. The fixed answer tests routing only.

### Runtime compatibility

- Added [Express](sdk/js/README.md) and [Fastify](sdk/js/FASTIFY.md) with a shared Node.js engine and TypeScript declarations. Both replay Python's reference scenarios. No Node reviewer stack is included yet.
- Extended the PaxBench workflow to exercise the optional decision SDK offline, verify the portable fixture, run the routing experiment and check JavaScript tests, declarations and package contents.
- Updated [architecture](ARCHITECTURE.md) and [security boundaries](SECURITY.md). The [integration checklist](docs/integration-checks.md) covers release checks. The separate site imports synthetic results only.

### Local verification

Python 3.14 ran 170 engine tests. The installed 0.2.0a1 wheel passed PaxBench and the parent workspace passed three additional private pilot checks. Node.js 26 ran 65 tests including real loopback Express requests and Fastify injection. Strict TypeScript compilation and an npm package dry run passed. The reference covered 27 cases and 1,851 requests per adapter. Check the workflow for results on CI runners.

## 2026-12-12 • advisory parity and persistence

Starting from 6b3f863. Work in progress for 0.2.0a2. Added an optional Gemini Decisions adapter using the envelope observed from google-genai 3.9.0 with an in-memory HTTP response. A first mock targeted the wrong HTTP library and failed at DNS with synthetic input and a fake key. The corrected check intercepted httpx2 and disabled DNS. No provider credential or customer data was used. Set Ollama's output schema and fixed generation options for repeatable local runs. Keeping the previous two benchmark suites unchanged.

### Integrated 0.2.0a2 checkpoint

- Ported [typed signals](sdk/js/CONTRACTS.md), [advisory routing](sdk/js/PIPELINE.md), and [model clients](sdk/js/MODELS.md) to Node with declarations. The new [shared advisory cases](compat/ADVISORY.md) cover 12 scenarios, 35 ordered findings and 29 rejected inputs. JavaScript cannot distinguish an integer from an integral float.
- Added a [portable recipe](docs/recipes.md). Local registries own model bindings, destinations and prompts. Verified 16 settings against three events each using [both runners](compat/README.md). The website records these exact outcomes. No browser-side inference or provider credentials.
- Added [SQLiteInbox](docs/durable.md), bounded [worker](docs/worker.md) polling and a read-only trend report. Persisted fields need explicit approval. Remote processing and repeat attempts default off. SQLite writes are synchronous, plaintext and restricted to a single host.
- Compared [local Qwen](benchmarks/providers.md) on 12 distinct synthetic examples over three passes. The model added no detections beyond the guard. One additional Node smoke request reached the same local model. Cloud was disabled and the temporary service was stopped. No hosted inference. Jev and Gemini Decisions are covered by simulated transports in both languages.
- Installed the 0.2.0a2 wheel and the Node alpha.2 tarball locally. Verified all six Node package entry points and the worker demo. Python 3.14 passed 239 engine tests plus three parent workspace pilot tests. Node 26 passed 115 tests, including loopback Express, with strict TypeScript compilation. The reference benchmark passed 27 middleware checks. See [release checks](docs/integration-checks.md).

### Linux CI follow-up

The first alpha 2 CI run (49033979882) exposed a SQLite lock timeout in the two-writer test despite a local pass. Added per-path FIFO admission inside a process so a burst of new transactions cannot overtake an older waiter. SQLite still arbitrates other processes. The 250 ms budget is shared between local queuing and the SQLite busy timeout. A blocked database can still reject submissions. Added local and external contention tests, verified recovery without partial writes, repeated the original test 30 times locally, and reran all 241 engine tests.

### Public alpha preparation

Prepared the existing Apache-2.0 engine and SDKs for public source access. The README uses the Paxarc mark and gateway illustration, links to the browser replay and gives separate FastAPI and Express startup commands. See [integration checks](docs/integration-checks.md) for the test environment. These changes leave the runtime and fixtures at the 3b36ba4 baseline. Installation remains from the source checkout. No package registry release or hosted service is included.

### Distribution preparation • 2026-12-12

The Python package now uses a standalone PyPI description. The Node package includes the Apache license and explicitly targets the public npm registry with the alpha tag. Package and documentation links use paxarc.com. The runtime and versions are unchanged. See [distribution checks](docs/distribution.md). Local wheel, source and npm builds passed strict Twine checks for the two Python archives, the installed wheel passed PaxBench, and a fresh npm install loaded all six entry points. Registry publication requires authentication and separate verification.

### 2026-12-12 · Paired policy experiments

Added the compare CLI, synthetic policy-1 matrix, pinned regression test and Node parity runner. The original flag study remains separate. See benchmarks/policies.md for assumptions and commands. Local checks passed for 251 Python and 115 Node tests, TypeScript, existing PaxBench and portable recipes. All 6,600 final Protect decisions matched across ASGI and Node core. No live traffic or measured production performance. Refresh the website snapshot from a clean engine commit.

### 2026-12-12 · Demo event viewer

A clean installed demo reproduced 429 on both /private and the event viewer after five failures in Protect mode. The demo now gives /private its own window. The SDK defaults are unchanged. The test in tests/test_engine.py exercises the demo app in both modes and verifies the latest event.

### 2026-12-12 · Descriptive names

Updated starter titles and descriptions, command help and guides. Stable profile IDs, thresholds, modes, model prompts, review strategies and serialized layer codes remain unchanged. PROFILE.md maps labels to IDs. Compare profile JSON without title and summary against 3260452. Recheck the benchmark and both SDKs before exporting the site.

### 2026-12-12 · Automation benchmark

Added automation_bench.py, 12 labeled fictional histories and a local Qwen snapshot with 24 loopback classifications. The benchmark scores seven reviewer combinations separately from enforcement. The two focused tests pass for archived label replay, input projection, expected statuses and a reviewer outage. See benchmarks/automation.md for commands, limitations and the proposed follow-up experiments. No live attack simulation or external model calls.
