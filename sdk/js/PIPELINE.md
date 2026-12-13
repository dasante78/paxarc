# Advisory review in Node.js

A pipeline reviews one recorded event. Its first finding reflects the guard's
decision. Each configured stage contributes a separate finding, even when
skipped. Reviewers cannot change the guard's response through this API.
Use [shared protection](ADAPTIVE.md) to pair a stored event ID with the
event via `onDefenseEvent` and send findings to `defense.recommend` for
operator review. See [models and settings](MODELS.md) for provider setup.

## Try an offline review

Run this synthetic example in an ES module. The guard saw an ordinary request,
the volume check flagged a burst, and a local reviewer recognized a scheduled
batch. All three findings remain visible.

```js
import { SignalSchema } from "@paxarc/basic/contracts";
import { Pipeline, ReviewInbox, Statistics } from "@paxarc/basic/pipeline";

const schema = new SignalSchema([{ name: "scheduled_batch", kind: "bool" }]);
const pipeline = new Pipeline([
  { layer: "1", source: "volume", model: new Statistics() },
  {
    layer: "1.5", source: "schedule", when: "flagged",
    model: {
      analyze(signals) {
        return signals.scheduled_batch ? "normal" : "uncertain";
      },
    },
  },
]);
const event = { requests: 90, failures: 0, status: 200, route: "*", reason: "normal" };
const values = { scheduled_batch: true };
const findings = await pipeline.run(event, { schema, values, window: 60 });
console.log(findings.map(f => f.label)); // ["normal", "suspicious", "normal"]

const inbox = new ReviewInbox({ flaggedOnly: false });
inbox.submit(event, values, schema, 60);
const [review] = await inbox.drain(pipeline, { limit: 10 });
console.log(review.map(f => f.label)); // Same three labels
```

`new Statistics(mean = 40, sd = 15)` flags request counts at least three
standard deviations above the mean, starting at 85 with those defaults.
Choose a baseline for the actual policy window. This fixed check does
not learn from traffic.

## Connect a guard

Pass the same `inbox` to [Express](README.md) or [Fastify](FASTIFY.md).
For example, using the schema and pipeline above with Express, run
`reviewPending()` from a separate scheduled task in the same process.

```js
import { createGuard } from "@paxarc/basic";

const guard = createGuard({
  inbox,
  signalSchema: schema,
  signalProvider: request => ({ scheduled_batch: request.job?.scheduled === true }),
});
async function reviewPending() {
  return inbox.drain(pipeline);
}
```

Use trusted application facts in the synchronous provider. The guard calls
`submit(event, values, schema, window)` as it records a response. Submission
never invokes a model. By default, `new ReviewInbox()` skips ordinary events.
Set `flaggedOnly: false` to include them. Reset events are always skipped.

- Each inbox holds up to `maxPending` records (default 256, range 1–10,000).
  `submit` returns true when queued. A full inbox discards the incoming event
  and increments `dropped`. Filtered events also return false and leave
  `dropped` unchanged. Check `pending` for the current queue length.
- Records retain counters, status, a sensitivity indicator, the recognized
  guard reason, window and reviewer-approved values. Actor, path, logged
  event signals and fields approved only for logs are omitted.
- `drain` takes at most `limit` entries (default 32, range 1–10,000). It
  removes each before reviewing it and returns a frozen array of result
  arrays in FIFO order. Use one drainer to preserve order across batches.
  There is no built-in schedule, retry or persistence. A crash can lose work.

## Configure reviewers

Pass 0–16 plain stage objects in priority order to `new Pipeline(stages, options)`.
Stage and option objects reject unknown keys so a typo in a limit or
destination cannot silently select the default.
Use a string layer from `1`, `1.5`, `2`, `3` or `4` and a stable
[source identifier](CONTRACTS.md). The default prompt is `Review this event`
and accepts 1–4,096 Unicode code points. Keep prompts and source names free
of private data.

Layer `0` reports `normal` for ordinary events and `suspicious` for
`auth_failure`, `auth_limit`, `rate_limit`, `ownership`, `adaptive_block`,
`operation_limit` or `tenant_limit`. Unknown reasons
yield `unavailable` with evidence `unknown_reason`. Calling `run` directly on
a reset skips the guard and all stages.

| Stage `when` | `strategy: "cascade"` (default) | `strategy: "parallel"` |
| --- | --- | --- |
| `always` (default) | Run in order | Run independently |
| `flagged` | Guard or any earlier stage reported `suspicious` | Guard reported `suspicious` |
| `uncertain` | Latest non-skipped finding was `uncertain` | Checks the guard only, which currently never reports `uncertain` |

A model implements `analyze(signals, prompt, signal)`. Return `normal`,
`suspicious` or `uncertain`, directly or via a promise. Pass the supplied
`AbortSignal` to cancellable operations. Exceptions, invalid labels,
timeouts and exhausted concurrency produce `unavailable` with evidence
`review_failed`, `invalid_label`, `timeout` or `capacity`. None triggers an
uncertainty fallback. Skipped stages report `condition`, `budget` or `reset`.
Results are frozen and follow configuration order in either strategy.

Each attempt receives fresh signals with `requests`, `failures`, `status`,
`sensitive` (route differs from `*`) and `window` (seconds, 1–3,600, default
60). Supply the actual guard window. Only [schema-approved](CONTRACTS.md)
fields from `values` join these signals. Invalid input rejects `run` before
any model executes. Reviewers receive no previous model output.

The default stage destination is `local`. Set `remoteRequired: true` on
network models, including loopback clients, and `destination: "remote"` on
their stages. The pipeline enforces this declaration. Custom reviewers are
trusted code and can access resources outside this API.

## Resource limits

- `maxCalls` (default 4, range 0–16) limits eligible attempts per event.
  A failure consumes an attempt. The same value bounds simultaneous calls
  across runs sharing the pipeline. Reuse one instance. Excess concurrent
  attempts report `capacity` immediately.
- `timeout` is a positive number of seconds per attempt (default 2, maximum
  60). Cascade waits can add up across stages. Parallel waits overlap.
  A timeout signals cancellation and discards late results. The slot stays
  occupied until the underlying call settles, possibly indefinitely.
- Callbacks run on the Node event loop. A blocking callback delays timers and
  other work. The pipeline can report a missed deadline only once control
  returns. Offload CPU-heavy work, set transport timeouts and budget provider
  retries separately. The pipeline counts calls to `analyze`.

## Verification

Local checkpoint on 2026-12-12 based on `6b3f863`. Node 26.7.0 passed all
16 pipeline tests, the examples above and strict TypeScript checks. From
`sdk/js`, run `node --test test/pipeline.test.js test/contracts.test.js test/models.test.js`
and `npm run typecheck` to verify `pipeline.js` and `pipeline.d.ts` with the
adapters. The 30 combined tests passed using synthetic data and mock
transports. No live inference, push or deployment from this workstream.
Next, rerun the full package suite after the cross-runtime fixtures land.
