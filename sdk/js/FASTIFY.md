# Try Paxarc Basic with Fastify 5

Use Node.js 20.3 or newer. From `sdk/js` in the checkout, run `npm ci`, then paste
this example into your shell. Fastify injects two synthetic requests in memory.

```sh
node --input-type=module <<'JS'
import Fastify from "fastify";
import { installFastify } from "@paxarc/basic/fastify";

const app = Fastify();
const guard = installFastify(app, { failures: 1, sensitive: ["/private"] });
app.get("/private", async (_, reply) => reply.code(401).send());

for (let i = 0; i < 2; i++) {
  const response = await app.inject("/private");
  const event = guard.events.at(-1);
  console.log(response.statusCode, event.action, event.reason);
}
await app.close();
JS
```

The default `monitor` mode prints `401 flag auth_failure` and then
`401 would_block auth_limit`. Add `mode: "protect"` to the options to see the
second request return 429 with `Retry-After` and skip the handler. A trusted
`denied` result of `true` returns 403 in protect mode. Keep application
authorization checks in place in all modes.

## Hook order and state

- Call `installFastify(app, options)` once before registering routes in the
  Fastify scope you want to cover. It adds an `onRequest` hook. Earlier hooks
  that send a response can end the request before Paxarc runs.
- The synchronous `principal(request)` and `denied(request)` callbacks receive
  the Fastify request before body parsing and validation. Use verified state
  from an earlier hook. Return a stable account ID or `null` for the principal
  and a boolean for the denial. Hook errors follow Fastify error handling.
- Anonymous traffic shares a bucket per socket peer, even with `trustProxy`
  enabled. Clients behind the same proxy may share limits. Each sensitive
  path matches the decoded URL path exactly, including any route prefix and
  trailing slash. Query parameters are ignored. Only list static paths that
  can appear in events.
- Requests count when the hook runs. The guard records the final status when
  the response finishes. Application 401 and 403 responses count as failures.
  A disconnected client can consume a request without a completion event.
- Each installation keeps its own in-memory counters. `guard.events` returns
  a snapshot of up to 1,000 recent events. `guard.reset()` clears counters and
  appends a reset event.

Run `node --test test/fastify.test.js` to replay the shared Python fixtures
and check Fastify hook behavior.
