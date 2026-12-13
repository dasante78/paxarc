# Paxarc for Node.js

Open-source ESM alpha for Express 5 and [Fastify 5](https://github.com/dasante78/paxarc/blob/main/sdk/js/FASTIFY.md). The default guard makes
decisions locally with Node.js built-ins. It needs no model, account or network
service. Basic counters are per guard. Optional [shared protection](ADAPTIVE.md)
adds persistent caps and reversible restrictions per tenant, account and
operation. Run `npm run adaptive` after installing dependencies on Node 24
with a POSIX filesystem to try approval and rollback without an API key.

[Playground](https://paxarc.com/playground/) · [Documentation](https://paxarc.com/docs/) · [Benchmarks](https://paxarc.com/labs/)

## Protect sensitive actions

Use [action checks](ACTIONS.md) to share a rolling record or token budget
across routes and require single-use approval before a delegated tool acts.
Call the gate after verifying permissions and before performing the action.
This opt-in module uses a private SQLite file on Node 22.13+ and POSIX.

## Optional live protection

Use [request-time checks](LIVE.md) to add shadow classification, local ML,
behavioral history, uncertainty escalation or a shared coordinator. Always
verify access in the application. This example assumes an existing Express
app and uses local shadow review with the default monitor policy.

```js
import { protect } from "@paxarc/basic";

const gate = protect({ ai: "behavior", sensitive: ["/report"] });
app.use(gate);
```

## Optional review after the response

Start with [typed inputs](https://github.com/dasante78/paxarc/blob/main/sdk/js/CONTRACTS.md) and the [in-memory pipeline](https://github.com/dasante78/paxarc/blob/main/sdk/js/PIPELINE.md). Load a [shared recipe](https://github.com/dasante78/paxarc/blob/main/docs/recipes.md) from application code and register only the [models](https://github.com/dasante78/paxarc/blob/main/sdk/js/MODELS.md) the app authorizes. Run `node replay.js` from this checkout for three synthetic examples. The default guard calls no model.

## Try Express

From `sdk/js` in the checkout, use Node.js 20.3 or newer and run

```sh
npm ci --ignore-scripts
npm run demo
```

In a second terminal, run this synthetic sequence within one minute.

```sh
for i in 1 2 3 4 5 6; do
  curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8040/private
done
```

All six responses are 401. In the demo terminal the first five events say
`flag` and `auth_failure`. The sixth says `would_block` and `auth_limit`.
Stop with Ctrl+C. Restart with `npm run demo -- --protect` and repeat the
sequence. The sixth response is now 429 and the event says `block`.
Stop and restart without `--protect` to return to observation.

## Add to an Express app

Install from the checkout with `npm install /absolute/path/to/paxarc/sdk/js` in
your app. Use your existing Express installation. TypeScript users also need
`@types/express`. In an ESM entry point, register the guard once before routes.

```js
import express from "express";
import { createGuard } from "@paxarc/basic";

const app = express();
const guard = createGuard({
  mode: "monitor",
  limit: 120,
  failures: 5,
  window: 60,
  sensitive: ["/billing"],
  sink: event => console.log(event.action, event.reason),
});

app.use(guard.middleware);
app.get("/billing", (_req, res) => res.sendStatus(401));
app.listen(8040, "127.0.0.1");
```

Default `monitor` records decisions and lets the application respond. `alert`
also logs non-normal events. `protect` adds enforcement. Keep the app's
authorization checks in every mode.

- A fixed window begins on the first request. The default allowance is 120
  requests or five observed app failures (401 or 403) in 60 seconds. The
  following request qualifies for a 429 with `Retry-After` rounded up in
  seconds. In monitor and alert modes `event.retry` records the proposed
  delay and the app controls all response headers.
- By default all paths share one bucket per actor. Each path in `sensitive`
  has its own bucket. Use exact, static, decoded paths that may appear in
  logs. For Express these are relative to the middleware mount point.
  Queries are ignored. Case and trailing slashes matter.
- To use trusted app state, put authentication middleware first, then pass
  `principal: req => req.account?.id ?? null` and, if available,
  `denied: req => req.accessDenied`. Supply a verified string, number or bigint
  ID and a strict boolean. A true denial takes priority and returns 403 in
  protect mode. These hooks run synchronously. Errors follow Express error
  handling. Never use an unverified client header as an identity or decision.
- With no principal, the socket peer address determines the bucket. Proxies
  can group different clients together, including with Express `trust proxy`
  enabled. Actor IDs are pseudonyms keyed separately for each guard.
- Requests count at entry. App responses count on the Node.js `finish`
  event. A client disconnect can consume allowance without a completion
  event. Concurrent requests can arrive before earlier failures count.

## Observe and reset

`guard.events` returns a snapshot of up to 1,000 recent events. The optional
`sink(event)` receives each frozen event. Queue work quickly. The guard
doesn't await delivery or retry failures. A custom `logger` can supply
`warn(message, event)` and `error(message)` in place of the console. Logging
and sink exceptions leave enforcement unchanged. The built-in events omit
request bodies, headers, query strings and raw identities.

`guard.reset()` clears windows and records a reset event. By default each
guard holds 10,000 buckets. Set `capacity` to adjust the bound. Eviction
removes the least recently used bucket. Restarts clear basic counters and different
workers have independent limits. Keep this alpha as a supplementary control.

## Verify

Run `npm test` and `npm run typecheck` in `sdk/js`. Tests exercise Express
on ephemeral loopback ports and Fastify in memory. Both adapters replay
the [Python reference cases](https://github.com/dasante78/paxarc/blob/main/compat/README.md) with an injected
`clock()` in monotonic seconds. The cases cover 1,851 synthetic requests
per adapter. They check sequential decisions, counters and responses.
