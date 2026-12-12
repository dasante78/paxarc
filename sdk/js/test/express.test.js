import assert from "node:assert/strict";
import { once } from "node:events";
import test from "node:test";
import express from "express";
import { createGuard } from "@paxarc/basic";

async function serve(t, app) {
  const server = app.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => new Promise(resolve => server.close(resolve)));
  return (path, options) => fetch(`http://127.0.0.1:${server.address().port}${path}`, options);
}

test("Express preserves streamed app responses, then blocks the next request", async t => {
  let now = 0;
  let calls = 0;
  const app = express();
  const guard = createGuard({
    mode: "protect", failures: 1, sensitive: ["/billing"],
    clock: () => now, logger: { warn() {}, error() {} },
  });
  app.set("trust proxy", true);
  app.use("/api", guard.middleware);
  app.use((_req, res) => {
    calls++;
    res.status(401).set("X-App", "original");
    res.write("Hello");
    res.end(" world");
  });
  const get = await serve(t, app);

  const first = await get("/api/private?secret=redacted", {
    headers: { Authorization: "redacted", "X-Forwarded-For": "192.0.2.1" },
  });
  assert.equal(first.status, 401);
  assert.equal(first.headers.get("x-app"), "original");
  assert.equal(first.headers.get("retry-after"), null);
  assert.equal(await first.text(), "Hello world");
  assert.equal(guard.events.length, 1);
  assert.equal(guard.events[0].action, "flag");

  now = 2.4;
  const limited = await get("/api/other", { headers: { "X-Forwarded-For": "192.0.2.2" } });
  assert.equal(limited.status, 429);
  assert.equal(limited.headers.get("cache-control"), "no-store");
  assert.equal(limited.headers.get("retry-after"), "58");
  assert.equal(await limited.text(), "");
  assert.equal(calls, 1);
  assert.equal(guard.events[1].failures, 1);
  assert.equal(guard.events[1].actor, guard.events[0].actor);

  const billing = await get("/api/%62illing?secret=redacted");
  assert.equal(billing.status, 401);
  assert.equal(await billing.text(), "Hello world");
  assert.equal(guard.events[2].route, "/billing");
  assert.doesNotMatch(JSON.stringify(guard.events), /redacted|private|127\.0\.0\.1|192\.0\.2/);
});

test("Express honors trusted decisions and hands invalid hooks to its error handler", async t => {
  const app = express();
  let user = 0;
  let forbidden = true;
  const guard = createGuard({
    mode: "protect", limit: 1,
    principal: req => req.account, denied: req => req.forbidden,
    logger: { warn() {}, error() {} },
  });
  app.use((req, _res, next) => {
    req.account = user;
    req.forbidden = forbidden;
    next();
  });
  app.use(guard.middleware);
  app.get("/", (_req, res) => res.status(204).end());
  app.use((error, _req, res, _next) => res.status(500).send(error.message));
  const get = await serve(t, app);

  const block = await get("/");
  assert.equal(block.status, 403);
  assert.equal(block.headers.get("cache-control"), "no-store");
  assert.equal(block.headers.get("retry-after"), null);
  assert.equal(await block.text(), "");
  assert.equal(guard.events[0].failures, 0);
  forbidden = false;
  assert.equal((await get("/")).status, 429);
  user = 1;
  assert.equal((await get("/")).status, 204);
  forbidden = "false";
  const error = await get("/");
  assert.equal(error.status, 500);
  assert.match(await error.text(), /boolean/);
  assert.equal(guard.events.length, 3);
});
