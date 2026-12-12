import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";
import { createGuard } from "@paxarc/basic";
import { cases, expand, policy } from "../fixtures.js";

for (const { name, mode, steps } of cases) {
  test(`Express: ${name} (${mode})`, () => {
    let now;
    const events = [];
    const guard = createGuard({
      ...policy, mode,
      principal: req => req.user,
      denied: req => req.denied,
      clock: () => now,
      sink: event => events.push(event),
      logger: { warn() {}, error() {} },
    });

    for (const { request, expect } of expand(steps)) {
      now = request.second;
      const headers = new Map();
      const res = new EventEmitter();
      res.setHeader = (key, value) => headers.set(key.toLowerCase(), value);
      res.end = () => res.emit("finish");
      let called = false;
      guard.middleware(request, res, () => {
        assert.equal(called, false);
        called = true;
        res.statusCode = request.status;
        res.end();
      });
      assert.equal(events.length, 1);
      const { action, reason, status, requests, failures, route, retry } = events.pop();
      assert.equal(status, res.statusCode);
      assert.equal(route, policy.sensitive.includes(request.path) ? request.path : "*");
      assert.equal(headers.get("cache-control"), called ? undefined : "no-store");
      assert.equal(headers.get("retry-after"), expect.retry ? String(expect.retry) : undefined);
      if (!called) assert.equal(retry, expect.retry);
      assert.deepEqual(
        { action, reason, status, requests, failures, called, retry: Number(headers.get("retry-after") ?? 0) },
        expect,
        `${request.path} second ${now}, expected request ${expect.requests}`,
      );
    }
  });
}
