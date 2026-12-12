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
