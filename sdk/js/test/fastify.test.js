import assert from "node:assert/strict";
import test from "node:test";
import Fastify from "fastify";
import { installFastify } from "@paxarc/basic/fastify";
import { cases, expand, policy } from "../fixtures.js";

const logger = { warn() {}, error: assert.fail };

for (const { name, mode, steps } of cases) {
  test(`Fastify: ${name} (${mode})`, async t => {
    const app = Fastify();
    t.after(() => app.close());
    let current;
    let called;
    const guard = installFastify(app, {
      ...policy, mode, logger,
      principal: () => current.user,
      denied: () => current.denied,
      clock: () => current.second,
    });
    app.get("/*", async (_, reply) => {
      called = true;
      return reply.code(current.status).send();
    });

    let count = 0;
    for (const { request, expect } of expand(steps)) {
      current = request;
      called = false;
      const response = await app.inject(request.path);
      const events = guard.events;
      assert.equal(events.length, ++count);
      const { action, reason, status, requests, failures, route } = events.at(-1);
      assert.equal(status, response.statusCode);
      assert.equal(route, policy.sensitive.includes(request.path) ? request.path : "*");
      assert.equal(response.headers["cache-control"], called ? undefined : "no-store");
      const retry = Number(response.headers["retry-after"] ?? 0);
      assert.deepEqual({ action, reason, status, requests, failures, called, retry }, expect,
        `request ${count} at second ${current.second}`);
    }
  });
}

test("Fastify counts the final reply status, including onSend changes", async t => {
  const app = Fastify();
  t.after(() => app.close());
  const guard = installFastify(app, { mode: "protect", failures: 2, clock: () => 0, logger });
  app.addHook("onSend", async (request, reply, payload) => {
    if (reply.statusCode === 200) reply.code(403);
    return payload;
  });
  app.get("/", async () => "restricted");
  app.get("/login", async (_, reply) => reply.code(401).send());

  assert.equal((await app.inject("/")).statusCode, 403);
  assert.equal((await app.inject("/login")).statusCode, 401);
  const blocked = await app.inject("/");
  assert.equal(blocked.statusCode, 429);
  assert.equal(blocked.headers["retry-after"], "60");
  assert.deepEqual(guard.events.map(event => [event.status, event.failures, event.reason]), [
    [403, 1, "auth_failure"], [401, 2, "auth_failure"], [429, 2, "auth_limit"],
  ]);
  guard.reset();
  assert.equal(guard.events.at(-1).reason, "reset");
  assert.equal((await app.inject("/")).statusCode, 403);
  assert.equal(guard.events.at(-1).requests, 1);
});

test("Fastify uses the socket peer and decoded path without query parameters", async t => {
  const app = Fastify({ trustProxy: true });
  t.after(() => app.close());
  const guard = installFastify(app, { mode: "protect", limit: 1, sensitive: ["/billing"], logger });
  app.get("/*", async () => "ok");
  const send = (url, forwarded) => app.inject({
    url, remoteAddress: "192.0.2.1", headers: { "x-forwarded-for": forwarded },
  });

  assert.equal((await send("/%62illing?sort=asc", "192.0.2.2")).statusCode, 200);
  assert.equal((await send("/billing?page=2", "192.0.2.3")).statusCode, 429);
  assert.equal((await send("/billing/", "192.0.2.3")).statusCode, 200);
  assert.deepEqual(guard.events.map(event => event.route), ["/billing", "/billing", "*"]);
  assert.equal(new Set(guard.events.map(event => event.actor)).size, 1);
});

test("Fastify uses an earlier hook's decision and skips handlers only in protect mode", async t => {
  for (const mode of ["monitor", "protect"]) {
    const app = Fastify();
    t.after(() => app.close());
    app.decorateRequest("accessDenied", false);
    app.addHook("onRequest", async request => { request.accessDenied = true; });
    const guard = installFastify(app, { mode, denied: request => request.accessDenied, logger });
    let calls = 0;
    app.get("/", async () => { calls++; return "ok"; });

    const response = await app.inject("/");
    const protect = mode === "protect";
    assert.equal(response.statusCode, protect ? 403 : 200);
    assert.equal(response.headers["cache-control"], protect ? "no-store" : undefined);
    assert.equal(response.headers["retry-after"], undefined);
    assert.equal(calls, protect ? 0 : 1);
    assert.equal(guard.events.length, 1);
    const [event] = guard.events;
    assert.equal(event.reason, "ownership");
    assert.equal(event.action, protect ? "block" : "would_block");
    assert.equal(event.failures, 0);
  }
});
