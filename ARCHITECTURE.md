# Paxarc Basic request flow

```mermaid
flowchart TD
  H[Reviewed Hub profile] --> P[Operator chooses thresholds and mode]
  A[HTTP request] --> G[ASGI, WSGI or Node guard]
  P --> G
  T[Trusted identity and ownership hooks] --> G
  G --> R{Local policy}
  R -->|Monitor, alert or allowed| F[Application and its authorization]
  R -->|Protect and matched| B[Guard returns 403 or 429]
  F -->|Response starts| E[Local event]
  B --> E
  C[Typed application signals] --> V{Validate and filter}
  V -->|Log fields| E
  E --> D[Recent events or configured sink]
  E -->|Reduced observation| Q[In-memory inbox or Python SQLite]
  V -->|Reviewer fields| Q
  Q -->|Explicit drain| Y[Pipeline with call and time limits]
  Y --> Z[0 Recorded guard reason]
  Y --> J[1 Statistics or classifier]
  Y --> K[1.5 Fixed choice decision]
  Y --> U[2 Fast language model]
  Y --> I[3 Reasoning model]
  Y --> N[4 Offline reviewer]
  Z & J & K & U & I & N --> W[Structured findings]
  W --> HN[Operator review]
  W -. SQLite .-> TR[Offline trend report]
  TR --> HN
  RC[Recipe + trusted local registry] --> Y
  D -. Demo JSONL .-> M[Optional offline review]
  D -. Explicit reduced export .-> O[Optional private pilot]
  S[Synthetic cases] --> X[PaxBench]
  X -->|Tests middleware in memory| G
  X --> L[Results for Labs]
```

The package runs inside each worker. The website distributes examples and reads a snapshot of benchmark output. It cannot observe live traffic or change deployed policy. A reviewed profile sets thresholds. The application's owner supplies trusted hooks, opts into protection and retains responsibility for authorization.

1. Start with [the integration](examples/app.py). Read guard.begin and classify in [engine.py](paxarc/engine.py) to change identity or policy behavior. Requests share a per-actor bucket except for explicitly configured paths.
2. The middleware observes 401 and 403 responses from the app, so the failure threshold affects the following request. Fixed windows expire automatically. An ownership denial applies to that request. Each worker has its own counters.
3. Review is a separate call in [review.py](paxarc/review.py). An advisory label has no path to enforcement. The demo writes JSON lines. A normal SDK installation retains a bounded in-memory history unless a sink is provided.
4. Add a case to [runtime_bench.py](paxarc/runtime_bench.py) and a corresponding test, then [run PaxBench](benchmarks/README.md). The synthetic checks use an in-memory stub. FastAPI integration is tested separately.

## Data contract

The Python and Node guards emit events with `schema_version` equal to `1.0`, a timestamp, keyed actor pseudonym, route bucket, HTTP status, request and failure counts, reason, action, retry seconds and a signals mapping. Python can read trusted older demo records missing the version and mapping. Both runtimes retain only approved log fields in this mapping. The runtimes use independent keys and clocks. Compare behavior with [fixtures](compat/README.md) instead of comparing actor identifiers.

The Python [inbox](docs/inbox.md), [pipeline](docs/pipeline.md) and [Node equivalents](sdk/js/PIPELINE.md) are opt-in. Choose stages in configuration order or review independently in parallel. Layers describe roles. System 4 runs a supplied reviewer on an individual event. Python also supports a [durable local queue](docs/durable.md), bounded polling and [offline trend reports](docs/worker.md). [Findings](docs/findings.md) can disagree. The summary keeps suspicious evidence visible and cannot write policy.

### Paired policy replay

[Policy experiments](benchmarks/policies.md) send fixed synthetic schedules through fresh ASGI middleware instances. The benchmark records application entry and the response independently of rule labels. It never reads deployment config, runtime logs or model outputs. The Node core replays the same schedules in CI.
