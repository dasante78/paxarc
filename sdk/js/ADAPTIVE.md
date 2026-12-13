# Share scoped protection between local workers

Run `npm ci --ignore-scripts` and `npm run adaptive` in `sdk/js` on Node 24
and a POSIX filesystem. The [Fastify example](adaptive-example.js) runs
entirely in memory apart from a temporary, private SQLite file. It checks
that Alice gets 200, a local reviewer proposes a hold, an operator approves
it, Alice gets 429 while Bob still gets 200, and rollback restores Alice's 200.

## Connect an authenticated endpoint

Keep authorization in your app. In this Express example, authentication has
already verified `req.account` and the route serves one operation.

```js
import { createGuard } from "@paxarc/basic";
import { Defense } from "@paxarc/basic/adaptive";

const defense = new Defense(".paxarc/node.sqlite", {
  mode: "approval", threshold: 10, window: 60, ttl: 120, retention: 86400,
});
const options = {
  mode: "monitor",
  defense,
  principal: req => JSON.stringify([req.account.tenant, req.account.id]),
  scope: req => ({
    tenant: req.account.tenant, actor: req.account.id, operation: "export",
  }),
};
app.post("/export", authenticate, createGuard(options).middleware, exportHandler);
```

For [Fastify](FASTIFY.md), use `installFastify(app, options)` inside a
plugin scoped to that operation, after your authentication `onRequest` hook.
For multiple operations, map each route to a stable, non-sensitive label
using trusted application code. Never take identity or operation from a
client header or query. The synchronous scope hook returns nonempty tenant
and actor strings of up to 256 bytes each and a label matching
`[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`. Return `null` to deliberately skip scoped
protection. Basic checks still run. Invalid scopes throw.

Start with the guard in `monitor` or `alert`. Review events before changing
the guard to `protect`. An application denial or basic request limit takes
precedence. A matching active restriction, tenant cap or operation cap then
produces 429 with `Retry-After` in protect mode. Other modes report
`would_block`. This path requires no model. [Live checks](LIVE.md) add an optional wait.

## Decide what needs review

Each scope has its own window starting at first use. By default, ten 2xx
responses completed within the same 60-second window create one incident.
After three previous windows with traffic, a count of at least three and
more than triple the mean success count of the last ten such windows can
also create an incident. Check for legitimate batches before restricting
access. This is a heuristic and can miss changes in behavior.

| Defense mode | What happens |
| --- | --- |
| `observe` | Records observations without allowing approval. Explicit operator caps still apply. |
| `approval` (default) | An operator must approve any new temporary restriction. |
| `auto` | In protect mode, the configured success threshold can activate a temporary restriction, including when a review was already pending. A baseline or model finding alone cannot activate it. |

Use `defense.incidents()` to select a pending incident. Run the following in
trusted operator code, separate from request handlers and model callbacks.

```js
const preview = defense.preview(id);
console.log(preview.operation, preview.reason, preview.wouldBlock, preview.ttl);
// After an operator confirms the scope and impact
const hold = defense.approve(id, { expectedVersion: preview.currentVersion });
// If the operator later decides to undo this hold
defense.rollback(hold.id, { expectedVersion: hold.version });
```

`preview` counts retained events for this exact scope. `wouldBlock` counts
previously unblocked events. This estimates exposure without replaying
timing or judging whether each event was legitimate. Use `reject` on a
pending incident to decline. Re-read before retrying a stale version.
One incident per scope and window prevents immediate reactivation after
rejection or rollback. Active holds last `ttl` seconds. Pending requests
expire after an hour or the retention period, whichever is shorter.

## Adjust request caps

```js
defense.setLimit("export", 20);                            // Per actor in each tenant
defense.setLimit("export", 80, { tenant: "demo" });        // Across that tenant
defense.setLimit("export", 5, { tenant: "demo", actor: "alice" });
defense.setLimit("export", null, { tenant: "demo", actor: "alice" }); // Remove this cap
```

Attempts count at entry, including earlier requests in the current window
and blocked requests. Caps persist until removed. A narrower cap cannot
loosen a broader one. Pass `expectedVersion` from `status().version` for
concurrent edits, check `rules()` for current caps and `history()` for the
prior cap. `events()`, `incidents()` and `history()` return newest first,
100 rows by default, up to 1,000. The event counters refer to the basic
guard. The incident count refers to successful scoped completions.

## Use an optional reviewer

With `onDefenseEvent(id, event)`, enqueue the pair on successful event storage
and run `const findings = await pipeline.run(event)` in a separate task.
Pass a nondefault guard window and trusted typed signals to the
[pipeline](PIPELINE.md) as needed. `defense.recommend(id, findings)` accepts
validated non-guard suspicious findings for a recent unblocked event.
It can create a pending review, return an existing incident, or return
`null` if ineligible. A missing or purged event ID throws. Limit the queue,
handle dropped events and keep each ID paired with the event and database
that produced it. The [example](adaptive-example.js) demonstrates this flow.

## Operations and limits

- This optional import uses [Node's built-in SQLite](https://nodejs.org/api/sqlite.html).
  Use Node 22.13+ on the 22 line or Node 24+. Use a dedicated file in a
  private local directory, owned by the service account with permissions
  0700 for the directory and 0600 for the file. Keep it outside source
  control and web roots. Use a separate file for Python.
- All Node workers sharing the file must use the same Defense settings.
  The file contains a secret, keyed scope hashes, operation labels,
  counters, outcomes and policy history. Protect it like application logs.
  Retention defaults to one day and supports up to 30 days. Expiration and
  cleanup run on access. Plan separately for backups and idle files.
- SQLite writes are synchronous and can delay the event loop. A busy or
  unavailable SQLite store during entry logs an error and falls back to
  basic guard rules. Storage failures after the response are logged.
  Monitor these errors and keep independent application authorization.
  For separate hosts use the experimental [Python coordinator](LIVE.md#connect-several-hosts).
- Guard resets leave the database intact. Drain pending work and call
  `defense.close()` on shutdown.

## Preview a cap, restore a limit and check storage

A temporary cap keeps permitting some requests within each window. By default
approval still pauses the entire operation. Pass the same cap to preview and
approval. For example, after inspecting the pending incident with ID 1, run

```js
const preview = defense.preview(1, {cap: 5});
console.log(preview.wouldBlock, preview.successful);
// Only after the operator has confirmed this exact change
defense.approve(1, {cap: 5, expectedVersion: preview.currentVersion});
console.log(defense.preview(1).outcomes);
```

Replay uses retained attempts grouped by stored window and ordered by event
ID. Concurrent completion order can differ from admission order. Outcome
counts describe the matching scope after activation, including overlapping
limits. They do not establish causality. Expiry and rollback end the cap.

To reverse a persistent limit edit, inspect `defense.history()` and call
`defense.undoLimit(historyId, {expectedVersion: defense.status().version})`
using the version reviewed by the operator. A later edit to that scope
prevents undoing the older change.

`defense.storage()` reports database bytes, schema revision and `maxMb`.
The default ceiling is 512 MiB. Call `defense.storage(1024)` to set 1 GiB.
This bounds database pages, excluding auxiliary files, journals and backups.
Watch for write failures. The first updated worker adds tables to old Node
stores and advances the schema to 1. Stop all old writers first. Back up
offline and upgrade workers together. Old code can misinterpret temporary
caps as full holds. Restore matching code and data together on rollback.
