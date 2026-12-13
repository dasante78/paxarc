# Live checks for Node.js

Start in shadow mode. A reviewer can evaluate a request before the application handler runs. Review the flags and fallback rate before opting into enforcement. Keep authentication and authorization in the application in every mode.

## Run a synthetic request

From `sdk/js`, run `npm ci --ignore-scripts`. Save this example as an ES module in that directory and run it on Node 24. It uses Fastify’s in-process client and a teaching score. No listener, provider, key or database is required.

```js
import Fastify from "fastify";
import { Live } from "@paxarc/basic";
import { installFastify } from "@paxarc/basic/fastify";
import { ScoredModel } from "@paxarc/basic/models";

const app = Fastify();
const score = new ScoredModel(
  ({ requests }) => requests > 2 ? 0.95 : 0.05,
  { threshold: 0.85 },
);
const check = new Live(score, {
  action: "throttle", retry: 30, shadow: false,
  timeout: 0.2, calls: 100, concurrency: 4, fallback: "flag",
});
const guard = installFastify(app, {
  mode: "protect", sensitive: ["/report"], live: { "/report": check },
});
app.get("/report", async () => ({ rows: 2 }));
for (let i = 0; i < 3; i++) {
  console.log((await app.inject("/report")).statusCode);
}
console.log(guard.events.at(-1).live);
await app.close();
```

Expect 200, 200, 429. The third request never reaches the report handler. Switch to `shadow: true` to see three 200s and a `live_shadow` flag. An application denial or existing cap takes precedence and skips live classification. An application 401 or 403 records an access failure even when a reviewer flags the request.

## Connect Express

The following example assumes Express, an existing route and verified application state available before this middleware. Set `principal` independently for base counters. Use `scope` for behavior and shared protection. Return `null` to skip only the shared check. Live checks still run for paths in the map, using the local principal or connecting address when the scope is absent.

```js
import { protect, Live, Behavior } from "@paxarc/basic";

const behavior = new Behavior({ learning: 20, history: 128, threshold: 40 });
const exportsCheck = new Live(null, {
  behavior,
  volume: req => req.job.rowCount,
  learn: req => req.job.approved === true,
  action: "throttle",
  shadow: true,
});
const gate = protect({
  mode: "monitor",
  sensitive: ["/report"],
  principal: req => JSON.stringify([req.account.tenant, req.account.id]),
  scope: req => req.path === "/report" ? {
    tenant: req.account.tenant, actor: req.account.id, operation: "report",
  } : null,
  live: { "/report": exportsCheck },
  adaptive: "approve",
});
app.use(gate);
```

Supply trusted, synchronous hooks. The application verifies the account and computes all job metadata. Map exact decoded paths as seen by middleware, including method-independent trailing slashes and alternate routes. Express paths are relative to the mount point. Register middleware where its path view matches your application and test every alias. Passing a single `Live` instead of a map covers all requests reaching the guard.

`adaptive` is optional. The values `observe`, `approve` and `auto` create a local [Node defense store](ADAPTIVE.md) under `PAXARC_HOME/node.sqlite` or `.paxarc/node.sqlite`. Supply `directory` for another private root and `adaptiveOptions` to customize the window, threshold, TTL or retention. Use Node 22.13+ on the 22 line or Node 24+ on POSIX. Inspect the store through `gate.defense`. Call `gate.close()` after draining work on application shutdown. Fastify closes stores it creates when the app closes. If you supply a defense instance, you own its lifecycle.

## Understand behavior

The local heuristic counts completed trusted examples by tenant, actor and operation, including actor transitions across operations. It also computes actor, operation and tenant rates over the guard window. Use `new Live(null, { behavior })` to use the risk threshold alone or pass an explicit reviewer to evaluate these features.

The reference needs 20 accepted examples by default. After that, unusual UTC hours add 20 points, weekdays 15, unfamiliar transitions 25, a volume above three times the larger of one and the reference median 40, and an actor rate above three times the median 30. Recent alerts for that scope add five each, up to 20. Scores stop at 100. These weights are heuristics. A score is not a calibrated probability.

Only a completed 2xx response with a normal label and no anomalous features can become a reference example. A false `learn` result excludes a request from learning. Use a trusted enrollment period or approved jobs for learning. An account with too little ordinary history may never reach the threshold. Memory is local to the behavior instance and resets on restart. Buckets use keyed pseudonyms, a bounded history and least-recently-updated eviction. Idle histories can remain until eviction. Shared defense counters and the coordinator do not synchronize this learning.

## Choose a model and fallback

For one reviewer across all paths, pass `protect({ ai: "ollama", model: "qwen2.5:1.5b", mode: "monitor" })`. Use an installed local model and disable cloud features in the service itself. Other names are `behavior`, `statistics`, `jev`, `gemini`, `openai`, `anthropic` and `compatible`. Hosted calls require `localOnly: false`. See [provider setup](MODELS.md). Set `liveOptions` to customize the defaults or use `new Live(reviewer, options)` for path-specific review.

- A reviewer implements `analyze(signals, prompt, abortSignal)` and returns `normal`, `suspicious` or `uncertain`, directly or asynchronously. It receives request and failure counts, the window and a sensitive-path flag. No HTTP outcome exists yet.
- Set `escalate` to a second reviewer for an uncertain first decision. The whole review shares one deadline. Invalid labels, exceptions and capacity errors use fallback. A timeout signals cancellation. In-flight work retains its slot until settlement. A synchronous CPU-bound callback can still block Node, so isolate expensive work.
- `action` applies to suspicious reviews. `fallback` applies to uncertain or unavailable reviews. Both default to `flag`. `allow` leaves the application decision intact. `block` requests HTTP 403 and `throttle` requests HTTP 429 with `Retry-After`. Neither can stop a request unless `shadow: false` and `mode: "protect"` are both set. An outage in shadow mode records `live_unavailable`. Shadow classification still waits for the reviewer.
- `calls` defaults to 100 model attempts over the instance lifetime, including escalation, failures and timeouts. `concurrency` defaults to four. Set `costPerCall` and `budget` in equal estimated units. Restarting resets these limits. Cap provider spending independently. The standalone behavior heuristic makes no provider calls.
- For additional trusted facts, pair a [SignalSchema](CONTRACTS.md) in `schema` with a synchronous `values(request)` function. Only fields approved for the specific destination reach that reviewer. Mark all custom network clients `remoteRequired: true`. Network reviewers, including loopback Ollama, receive behavior features only when `shareBehavior: true`. Custom code is trusted and runs in-process.
- Inspect `check.decisions` for the last 1,000 classifications. `gate.events` and `guard.events` associate `live` metadata with the final request reason. Review label history, failure codes, elapsed milliseconds, risk and evidence. Keep these local and protect logs.

## Reuse Python setup

```js
import { protect } from "@paxarc/basic";
import { loadSettings } from "@paxarc/basic/settings";

app.use(protect({
  settings: loadSettings(),
  sensitive: ["/report"],
}));
```

`inline` defaults to `off`. Choose `shadow` or `enforce` to use the configured provider on exactly the supplied sensitive paths. `latency_ms`, `action`, `fallback`, budget and provider settings apply. Restart after changing settings. Database files remain separate.

## Connect several hosts

Use the [experimental Python coordinator](../../docs/coordinator.md) with a private authenticated network. Run the coordinator and manage rules on the Python host. The example assumes a provisioned secret of 32–128 random bytes in a private file.

```js
import { readFileSync } from "node:fs";
import { RemoteDefense, protect } from "@paxarc/basic";

const defense = new RemoteDefense("https://coordinator.internal", {
  key: readFileSync(process.env.PAXARC_COORDINATOR_KEY_FILE),
  timeout: 0.25,
  onUnavailable: "deny",
});
app.use(protect({
  defense, mode: "monitor",
  scope: req => req.path === "/report" ? {
    tenant: req.account.tenant, actor: req.account.id, operation: "report",
  } : null,
}));
```

Use the same byte sequence, operation labels and verified IDs across clients. The client signs attempts and outcomes and checks signed responses. No redirects or retries. Only numeric loopback can use HTTP. Synchronize clocks. Attempts wait for a reply before classification. Outcomes are submitted asynchronously after response completion. Check `defense.pending` before shutdown. Timeouts, invalid replies and capacity exhaustion default to a 503 for an otherwise allowed scoped request in protect mode. `onUnavailable: "local"` keeps the other local checks running. A failed outcome write can lose evidence. The coordinator remains a single-writer dependency. Independent authorization and outage drills are essential.

Run `PYTHONPATH=. python sdk/js/coordinator-smoke.py` from the repository root after installing Python FastAPI extras and Node dependencies. This exercises synthetic actors against a temporary Uvicorn process on loopback. Cross-host TLS, high availability and failover need separate deployment verification.
