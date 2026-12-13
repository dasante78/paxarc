# Paxarc request flow

```mermaid
flowchart TD
  H[Starter settings] --> P[Operator chooses thresholds and mode]
  A[HTTP request] --> G[ASGI, WSGI or Node guard]
  P --> G
  T[Trusted identity and ownership hooks] --> G
  G --> R{Local policy}
  R -->|No match| SCOPE{Shared cap or active hold}
  SCOPE -->|No match| LIVE{Optional inline check}
  LIVE -->|Allow, flag or shadow| F[Application and its authorization]
  LIVE -->|Enforce block or throttle| B
  SCOPE -->|Enforce restriction| B
  R -->|Preview match| F
  SCOPE -->|Preview match| F
  E --> DB[Scoped events]
  DB --> AID[Grouped investigation]
  AID --> HN
  HN -->|Preview and approve| SCOPE
  R -->|Enforce and rule matched| B[Guard returns 403 or 429]
  F -->|Direct response or denial| E[Local event]
  F -->|Sensitive action| AC{Permission, approval and budget}
  AC -->|Denied or unavailable| E
  AC -->|Reserve upper bound| RUN[Release bounded data or dispatch tool]
  RUN -->|Confirmed usage| ST[Settle once]
  ST --> E
  RUN -->|Outcome unknown, keep reservation| E
  B --> E
  C[Typed application signals] --> V{Validate and filter}
  V -->|Log fields| E
  E --> D[Recent events or configured sink]
  E -->|Reduced observation| Q[In-memory inbox or Python SQLite]
  V -->|Reviewer fields| Q
  Q -->|Explicit drain| Y[Pipeline with call and time limits]
  Y --> Z[Request rules]
  Y --> J[Statistical checks]
  Y --> K[Decision models]
  Y --> U[Chat models]
  Y --> I[Reasoning models]
  Y --> N[Background review]
  Z & J & K & U & I & N --> W[Structured findings]
  W --> HN[Operator review]
  W -. SQLite .-> TR[Offline trend report]
  TR --> HN
  RC[Recipe + trusted local registry] --> Y
  D -. Demo JSONL .-> M[Optional offline review]
  D -. Explicit reduced export .-> O[Optional private pilot]
  S[Synthetic cases] --> X[PaxBench]
  X -->|Tests middleware in memory| G
  X --> L[Benchmark results]
```

The package runs inside each worker. The website distributes examples and reads a snapshot of benchmark output. It cannot observe live traffic or change deployed policy. A reviewed profile sets thresholds. The application's owner supplies trusted hooks, opts into protection and retains responsibility for authorization.

1. Start with [the integration](examples/app.py). Read guard.begin and classify in [engine.py](paxarc/engine.py) to change identity or policy behavior. Requests share a per-actor bucket except for explicitly configured paths.
2. The middleware observes 401 and 403 responses from the app, so the failure threshold affects the following request. Fixed windows expire automatically. An ownership denial applies to that request. Each worker has its own counters.
3. Review is a separate call in [review.py](paxarc/review.py). An advisory label can open a proposal through an explicit [review step](docs/operations.md). Only an operator can approve it. The demo writes JSON lines. A normal SDK installation retains a bounded in-memory history unless a sink is provided.
4. Add a case to [runtime_bench.py](paxarc/runtime_bench.py) and a corresponding test, then [run PaxBench](benchmarks/README.md). The synthetic checks use an in-memory stub. FastAPI integration is tested separately.

## Optional shared state

After base checks, an authenticated scope selects a tenant, actor and operation. The [defense store](docs/adaptive.md) checks active holds and shared limits. A stricter base decision still wins. Once the response starts, the Python guard records the outcome and checks successful volume against the configured threshold and prior windows. Node observes response completion. Further review can request a time-limited hold. Only a configured volume trigger in automatic mode can skip approval. Later matching requests see the new state. A rollback or expiry ends that hold.

Use local SQLite per runtime or the [experimental Python coordinator](docs/coordinator.md). The [Node guide](sdk/js/ADAPTIVE.md) covers its local store. Neither the website nor the provider receives authority to write these stores.

## What each check does

The names below describe roles. Numeric IDs remain in saved review settings and results for compatibility.

| Name | ID | Purpose |
| --- | --- | --- |
| Request rules | 0 | Check counts and the app’s access decision. These checks take precedence over live reviews. |
| Statistical checks | 1 | Compare traffic with a reference. The example uses a fixed threshold. |
| Decision models | 1.5 | Choose normal, suspicious or uncertain. See [Jev and Gemini Decisions](docs/decision.md). |
| Chat models | 2 | Review selected details with a prompt and return a label. |
| Reasoning models | 3 | Give a second opinion or review a flagged event directly. |
| Background review | 4 | Review saved events separately from the request. |

## Data contract

The Python and Node guards emit events with `schema_version` equal to `1.0`, a timestamp, keyed actor pseudonym, route bucket, HTTP status, request and failure counts, reason, action, retry seconds and a signals mapping. Python can read trusted older demo records missing the version and mapping. Both runtimes retain only approved log fields in this mapping. The runtimes use independent keys and clocks. Compare behavior with [fixtures](compat/README.md) instead of comparing actor identifiers.

The Python [inbox](docs/inbox.md), [pipeline](docs/pipeline.md) and [Node equivalents](sdk/js/PIPELINE.md) are opt-in. Choose stages in configuration order or review independently in parallel. Background review runs a supplied reviewer on an individual event. Python also supports a [durable local queue](docs/durable.md), bounded polling and [offline trend reports](docs/worker.md). [Findings](docs/findings.md) can disagree. The summary keeps suspicious evidence visible and cannot write policy.

### Paired policy replay

[Policy experiments](benchmarks/policies.md) send fixed synthetic schedules through fresh ASGI middleware instances. The benchmark records application entry and the response independently of rule labels. It never reads deployment config, runtime logs or model outputs. The Node core replays the same schedules in CI.

## Reviewing automation

The [automation comparison](benchmarks/automation.md) demonstrates a replaceable local classifier and an optional chat reviewer on the same recorded events. The app projects three approved context fields through SignalSchema. Only the final request in each history queues an event. The queue includes ordinary events in this experiment to measure concerns that rules miss. This particular comparison uses background findings. Opt-in [live models](docs/live.md) run separately, before the handler.

## Protect an action inside the handler

After verifying permission, use [ActionGate](docs/actions.md) immediately before the side effect. One dedicated database can serve Python and Node on a single host. A transaction checks actor and tenant allowances, consumes any required approval and charges the maximum authorized work. A later verified settlement can release unused capacity. Rolling totals can inform a local reviewer. Only a successful reservation permits the application to proceed. Uninstrumented operations are outside this control.
