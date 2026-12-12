# Application signals and findings

Use `@paxarc/basic/contracts` to declare small facts that trusted application
code computes. Keep request bodies, authentication material, personal data
and free-form user content out of these facts. The name filter cannot detect
a secret stored under an innocent name.

```js
import { SignalSchema } from "@paxarc/basic/contracts";

const signalSchema = new SignalSchema([
  { name: "verified", kind: "bool" },
  { name: "refund_count", kind: "int", destinations: ["local", "log"] },
  { name: "tier", kind: "str", destinations: ["local", "remote"] },
]);
const facts = { verified: false, refund_count: 2, tier: "basic" };
signalSchema.project(facts, "local");  // All three fields
signalSchema.project(facts, "log");    // { refund_count: 2 }
signalSchema.project(facts, "remote"); // { tier: "basic" }
```

## Enrich a guard

Pass these options to Express `createGuard` or Fastify `installFastify`.
In this example the app has already populated `request.account`.

```js
const options = {
  signalSchema,
  signalProvider(request) {
    const account = request.account;
    if (!account) return {};
    return { verified: account.verified, refund_count: account.refunds, tier: account.tier };
  },
  sink(event) {
    console.log(event.signals.refund_count);
  },
};
```

The guard calls the provider synchronously when recording a response,
including a blocked request. Keep the provider fast. Only `log` fields
appear in history, warnings and sink events. An optional trusted inbox gets
`submit(event, values, schema, window)` with **all** validated fields and the
policy window in seconds. Without a provider, values are empty and the schema
is undefined. A reset skips the provider and inbox.

A thrown exception, promise or invalid field discards the entire batch.
The guard still records the event and attempts inbox submission with empty
values. Provider and inbox failures produce generic error messages and leave
enforcement intact. The guard never waits for a promise.

## Configuration

A schema accepts up to 32 unique declarations. Names match
`[a-z][a-z0-9_]{0,63}`. The [name filter](contracts.js) excludes built-in
fields and common credential names. Omitting destinations grants only
`local`. An explicit list replaces that grant and must contain distinct
entries from `local`, `log` and `remote`. Serialize with `schema.toJSON()`
and restore with `new SignalSchema(definitions)`.

Supply a plain object of optional fields. Omit unavailable values. Unknown
fields, nulls and nested values fail validation. `validate(values)` returns a
copy of every supplied field for trusted code. Use `project(values, destination)`
at each boundary. Projection validates the whole object before filtering.

| Kind | Accepted JavaScript values |
| --- | --- |
| `bool` | `true` or `false` |
| `int` | Safe integers, including both ends of ±(2⁵³ − 1) |
| `float` | Finite numbers |
| `str` | Up to 128 printable Unicode code points, including the empty string |

JavaScript represents `1` and `1.0` identically. Both satisfy either numeric
kind in Node. Python distinguishes the two types, so convert integral floats
to Python `float` before validating values transported as JSON integers.

## Findings

```js
import { finding, parseFinding, summarize } from "@paxarc/basic/contracts";

const local = finding({ layer: "0", source: "guard", label: "normal" });
const offline = finding({
  layer: "2", source: "local_model", label: "unavailable",
  evidence: ["timeout"], recommendation: "review",
});
parseFinding(JSON.parse(JSON.stringify(offline)));
summarize([local, offline]); // "uncertain"
```

Use `finding` to create a frozen advisory record. Use `parseFinding` for
incoming objects, which must include `schema_version: "1.0"`. Both reject
unknown fields and unsupported versions.

- Use string layers `0`, `1`, `1.5`, `2`, `3` or `4`. The source and up to 16
  evidence codes each start with an ASCII letter or digit and contain up
  to 64 ASCII letters, digits, dots, underscores or hyphens. Evidence defaults
  to an empty array.
- A score defaults to null or can be a finite number from 0 to 1 inclusive.
  The recommendation defaults to `none` and can also be `review` or `notify`.
- An empty collection yields `unavailable`. Any `suspicious` label wins.
  A nonempty collection of only `normal` findings yields `normal`. Other
  combinations including `uncertain`, `unavailable` or `skipped` yield
  `uncertain`. Supply an explicit label for missing checks. The summary
  ignores scores and recommendations and cannot detect silent omissions.

## Verification

From `sdk/js`, run `node --test test/contracts.test.js test/engine.test.js`
and `npm run typecheck`. The 17 focused tests passed locally on 2026-12-12.
These cover `contracts.js`, response enrichment in `engine.js`, and both
adapters. The full `node --test` run at this checkpoint passed all 90 tests
then present with loopback enabled for Express. To verify an integrated
checkout, repeat the full suite after adding the shared compatibility cases.
