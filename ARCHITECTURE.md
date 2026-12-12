# Paxarc Basic request flow

```mermaid
flowchart TD
  H[Reviewed Hub profile] --> P[Operator chooses thresholds and mode]
  A[HTTP request] --> G[ASGI middleware]
  P --> G
  T[Trusted identity and ownership hooks] --> G
  G --> R{Local policy}
  R -->|Monitor, alert or allowed| F[FastAPI and its authorization]
  R -->|Protect and matched| B[Guard returns 403 or 429]
  F -->|Response starts| E[Local event]
  B --> E
  E --> D[Recent events or configured sink]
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
