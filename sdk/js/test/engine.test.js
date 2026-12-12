import assert from "node:assert/strict";
import test from "node:test";
import { createEngine } from "../engine.js";
import { createGuard } from "@paxarc/basic";

test("invalid policy options fail at startup", () => {
  for (const [name, maximum] of Object.entries({ limit: 100000, capacity: 100000, window: 3600, failures: 500 })) {
    for (const value of [0, -1, true, 1.5, "2", maximum + 1]) {
      assert.throws(() => createGuard({ [name]: value }), RangeError);
    }
  }
  for (const options of [
    { mode: "on" }, { sensitive: "/x" }, { sensitive: ["x"] }, { principal: "user" },
    { denied: true }, { clock: null }, { sink: {} }, { logger: null },
  ]) assert.throws(() => createGuard(options), TypeError);
});

test("decision hooks must return trusted, synchronous values", () => {
  for (const options of [
    { denied: () => 1 }, { denied: async () => false }, { principal: async () => "u" },
    { principal: () => ({}) }, { clock: () => NaN },
  ]) {
    const engine = createEngine(options);
    assert.throws(() => engine.begin({}, "/", "peer"), TypeError);
    assert.deepEqual(engine.events, []);
  }
});

test("separate pseudonyms for users, peers and guard instances, with LRU eviction", () => {
  const options = { capacity: 2, principal: req => req.id };
  const engine = createEngine(options);
  function send(id, guard = engine) {
    guard.begin({ id }, "/", "private-id").record(200);
    return guard.events.at(-1);
  }
  const first = send("private-id");
  assert.match(first.actor, /^[0-9a-f]{24}$/);
  assert.notEqual(first.actor, send(null).actor);
  const second = send("private-id");
  assert.equal(first.actor, second.actor);
  assert.equal(second.requests, 2);
  send("new");
  assert.equal(send(null).requests, 1);
  assert.notEqual(first.actor, send("private-id", createEngine(options)).actor);
  assert.doesNotMatch(JSON.stringify(engine.events), /private-id/);
});

test("reset and window rollover isolate late responses, preserving request order counters", () => {
  let now = 0;
  const guard = createEngine({ failures: 1, clock: () => now });
  const begin = () => guard.begin({}, "/", "peer");
  const first = begin();
  begin().record(200);
  first.record(403);
  first.record(403);
  assert.deepEqual(guard.events.map(e => e.requests), [2, 1]);
  assert.equal(guard.events.at(-1).failures, 1);
  const expired = begin();
  assert.equal(expired.retry, 60);
  now = 60;
  const pending = begin();
  expired.record(401);
  begin().record(200);
  assert.equal(guard.events.at(-1).failures, 0);
  guard.reset();
  assert.equal(guard.events.at(-1).action, "reset");
  pending.record(401);
  begin().record(200);
  assert.equal(guard.events.at(-1).requests, 1);
  assert.equal(guard.events.at(-1).failures, 0);
});

test("history is bounded, independent of snapshots and contains immutable events", () => {
  const guard = createGuard();
  for (let i = 0; i < 1001; i++) guard.reset();
  const snapshot = guard.events;
  assert.equal(snapshot.length, 1000);
  assert.throws(() => { snapshot[0].action = "allow"; }, TypeError);
  snapshot.pop();
  assert.equal(guard.events.length, 1000);
});

test("failed logging and rejected sinks leave decisions intact and omit error details", async () => {
  const errors = [];
  let warnings = 0;
  const logger = {
    warn() { warnings++; throw new Error("private"); },
    async error(message) { errors.push(message); throw new Error("private"); },
  };
  for (const mode of ["monitor", "alert", "protect"]) {
    const guard = createEngine({
      mode, logger, denied: req => req.denied,
      sink(event) {
        if (event.reason === "normal") throw new Error("private");
        return Promise.reject(new Error("private"));
      },
    });
    guard.begin({ denied: false }, "/", "peer").record(200);
    const denied = guard.begin({ denied: true }, "/", "peer");
    assert.equal(denied.status, mode === "protect" ? 403 : 0);
    denied.record(denied.status || 200);
    assert.equal(guard.events.at(-1).action, mode === "protect" ? "block" : "would_block");
  }
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(warnings, 2);
  assert.deepEqual(errors, Array(6).fill("Paxarc event sink failed"));
});
