import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";
import Fastify from "fastify";
import { createGuard } from "@paxarc/basic";
import { SignalSchema, finding, parseFinding, summarize } from "@paxarc/basic/contracts";
import { installFastify } from "@paxarc/basic/fastify";
import { createEngine } from "../engine.js";

const rows = [
  { name: "verified", kind: "bool" },
  { name: "count", kind: "int", destinations: ["local", "log"] },
  { name: "risk", kind: "float", destinations: ["remote"] },
  { name: "tier", kind: "str", destinations: ["local", "remote"] },
];
const schema = new SignalSchema(rows);
const facts = { verified: false, count: 0, risk: 0.2, tier: "basic" };

test("schema configuration is fixed and serialization returns fresh data", () => {
  const input = structuredClone(rows);
  const instance = new SignalSchema(input);
  input[1].destinations.push("remote");
  instance.toJSON()[1].destinations.push("remote");
  assert.throws(() => instance.fields[1].destinations.push("remote"), TypeError);
  assert.deepEqual(instance.toJSON()[0].destinations, ["local"]);
  assert.deepEqual(instance.toJSON()[1].destinations, ["local", "log"]);
  assert.deepEqual(new SignalSchema(JSON.parse(JSON.stringify(instance))).fields, schema.fields);
});

test("reject malformed, duplicate, reserved and credential fields", () => {
  const max = Array.from({ length: 32 }, (_, i) => ({ name: "v" + i, kind: "int" }));
  assert.deepEqual(new SignalSchema(max).validate({ v31: 1 }), { v31: 1 });
  for (const input of [
    {}, null, [null], [{}], [rows[0], rows[0]], [...max, rows[0]], Array(1),
    [{ name: "ok" }], [{ name: "ok", kind: "object" }], [{ ...rows[0], other: true }],
  ]) assert.throws(() => new SignalSchema(input), TypeError);
  for (const name of [
    "path", "schema_version", "signals", "status", "actor", "retry", "requests", "access_token",
    "api_key", "jwt", "password", "session_id", "cookie", "private_key", "auth", "xsrf",
    "__proto__", "a.b", "a\n", "A", "x".repeat(65), 12,
  ]) assert.throws(() => new SignalSchema([{ name, kind: "str" }]), TypeError);
  for (const destinations of [null, [], ["log", "log"], ["all"], [1], "local", Array(1)]) {
    assert.throws(() => new SignalSchema([{ ...rows[0], destinations }]), TypeError);
  }
});

test("projection checks hidden fields and copies only permitted own values", () => {
  assert.deepEqual(new SignalSchema().project({}, "log"), {});
  assert.deepEqual(schema.validate(facts), facts);
  assert.notEqual(schema.validate(facts), facts);
  assert.deepEqual(schema.project(facts, "local"), { verified: false, count: 0, tier: "basic" });
  assert.deepEqual(schema.project(facts, "remote"), { risk: 0.2, tier: "basic" });
  assert.deepEqual(schema.project(facts, "log"), { count: 0 });
  assert.throws(() => schema.project({}, "all"), TypeError);
  const names = new SignalSchema([{ name: "constructor", kind: "str", destinations: ["log"] }]);
  assert.deepEqual(names.project({}, "log"), {});
  assert.deepEqual(names.project({ constructor: "ok" }, "log"), { constructor: "ok" });
  for (const values of [
    null, [], new Map(), { verified: 0 }, { count: true }, { count: 1.1 }, { count: 2 ** 53 },
    { count: -(2 ** 53) }, { risk: Infinity }, { risk: NaN }, { risk: "0.2" }, { tier: null },
    { tier: "a\n" }, { tier: "a\u00a0" }, { tier: "\ud800" }, { tier: "a".repeat(129) },
    { tier: [] }, { tier: {} }, { private: true }, { [Symbol("private")]: true },
    Object.create({ count: 1 }), Object.defineProperty({}, "count", { value: 1 }),
    { get count() { throw new Error("private"); } },
  ]) {
    assert.throws(() => schema.project(values, "log"),
      error => error instanceof TypeError && !error.message.includes("private"));
  }
  for (const tier of ["", "🌍".repeat(128), "a b"]) {
    const values = { tier, count: Number.MAX_SAFE_INTEGER, risk: 1 };
    assert.deepEqual(schema.validate(values), values);
  }
});

const minimal = { source: "guard.v1", label: "normal", layer: "0" };

test("findings default locally and require a version on incoming data", () => {
  const result = finding(minimal);
  assert.deepEqual(result, { ...minimal, schema_version: "1.0", evidence: [], score: null, recommendation: "none" });
  assert.throws(() => parseFinding(minimal), TypeError);
  for (const layer of ["0", "1", "1.5", "2", "3", "4"]) {
    const evidence = ["rule_1"];
    const record = finding({ ...minimal, layer, evidence, score: 0, recommendation: "review" });
    evidence.pop();
    assert.deepEqual(record.evidence, ["rule_1"]);
    assert.throws(() => record.evidence.push("changed"), TypeError);
    assert.throws(() => { record.layer = "1"; }, TypeError);
    assert.deepEqual(parseFinding(JSON.parse(JSON.stringify(record))), record);
  }
});

test("invalid versions, labels, identifiers, recommendations and scores fail closed", () => {
  for (const change of [
    { schema_version: "2.0" }, { layer: 1 }, { layer: "5" }, { source: "a\n" }, { source: "" },
    { source: "x".repeat(65) }, { label: "block" }, { evidence: "x" }, { evidence: Array(1) },
    { evidence: Array(17).fill("x") }, { evidence: ["run()"] }, { evidence: [{}] },
    { action: "block" }, { recommendation: "allow" },
    ...[true, "1", NaN, Infinity, -0.1, 1.01].map(score => ({ score })),
  ]) assert.throws(() => finding({ ...minimal, ...change }), TypeError);
});

test("summary prioritizes suspicious labels and preserves missing checks", () => {
  const normal = finding({ ...minimal, score: 1 });
  const alert = finding({ ...minimal, label: "suspicious", score: 0, recommendation: "notify" });
  assert.equal(summarize([]), "unavailable");
  assert.equal(summarize([normal]), "normal");
  for (const label of ["skipped", "uncertain", "unavailable"]) {
    const missing = finding({ ...minimal, label });
    assert.equal(summarize([normal, missing]), "uncertain");
    assert.equal(summarize(new Set([normal, alert, missing])), "suspicious");
    assert.equal(summarize([missing, normal, alert]), "suspicious");
  }
});

test("guard rejects unpaired configuration and malformed inboxes at startup", () => {
  for (const options of [
    { signalSchema: schema }, { signalProvider: () => ({}) }, { signalSchema: {}, signalProvider: () => ({}) },
    { signalSchema: schema, signalProvider: true }, { inbox: {} },
  ]) assert.throws(() => createEngine(options), TypeError);
});

test("only the trusted inbox gets the full frozen snapshot and policy window", () => {
  const submissions = [], warnings = [], sinks = [], errors = [];
  let calls = 0;
  const engine = createEngine({
    mode: "protect", window: 15, denied: () => true,
    signalSchema: schema, signalProvider(request) { calls++; return request.facts; },
    inbox: { submit(...args) { submissions.push(args); } },
    logger: { warn(_, event) { warnings.push(event); }, error(message) { errors.push(message); } },
    sink(event) { sinks.push(event); event.signals.count = 1; },
  });
  const request = { facts: { ...facts } };
  const decision = engine.begin(request, "/", "peer");
  assert.equal(calls, 0);
  assert.equal(decision.status, 403);
  decision.record(decision.status);
  decision.record(200);
  request.facts.count = 2;
  const [event] = engine.events;
  assert.deepEqual(event.signals, { count: 0 });
  assert.deepEqual(warnings, [event]);
  assert.deepEqual(sinks, [event]);
  assert.deepEqual(errors, ["Paxarc event sink failed"]);
  assert.deepEqual(submissions, [[event, facts, schema, 15]]);
  assert.ok(Object.isFrozen(submissions[0][1]));
  engine.reset();
  assert.equal(calls, 1);
  assert.equal(submissions.length, 1);
  assert.deepEqual(engine.events.at(-1).signals, {});
});

test("enrichment failures discard all facts, isolate rejections and preserve enforcement", async () => {
  const submissions = [], errors = [];
  const providers = [
    () => ({ count: 1, tier: "private\n" }),
    () => { throw new Error("private"); },
    async () => { throw new Error("private"); },
    async () => facts,
  ];
  const engine = createEngine({
    mode: "protect", limit: 1, clock: () => 0, signalSchema: schema,
    signalProvider: req => req.provider(),
    inbox: { submit(event, values) {
      submissions.push(values);
      if (event.requests === 1) throw new Error("private");
      return Promise.reject(new Error("private"));
    } },
    logger: { warn() {}, error(message) { errors.push(message); throw new Error("private"); } },
  });
  for (const provider of providers) {
    const decision = engine.begin({ provider }, "/", "peer");
    decision.record(decision.status || 200);
  }
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(engine.events.map(event => event.status), [200, 429, 429, 429]);
  assert.deepEqual(engine.events.map(event => event.signals), [{}, {}, {}, {}]);
  assert.deepEqual(submissions, [{}, {}, {}, {}]);
  assert.equal(errors.length, providers.length * 2);
  assert.doesNotMatch(JSON.stringify([engine.events, errors]), /private/);
});

const options = {
  mode: "protect", limit: 1, clock: () => 0, signalSchema: schema,
  signalProvider: request => ({ ...facts, count: request.refunds ?? 0 }),
  logger: { warn() {}, error() {} },
};

test("Express captures app facts at finish and records a blocked request once", () => {
  const guard = createGuard(options);
  for (const expected of [204, 429]) {
    const request = { path: "/" };
    const res = new EventEmitter();
    res.setHeader = () => {};
    res.end = () => res.emit("finish");
    guard.middleware(request, res, () => {
      request.refunds = 2;
      res.statusCode = 204;
      res.end();
    });
    assert.equal(res.statusCode, expected);
  }
  assert.deepEqual(guard.events.map(event => event.signals), [{ count: 2 }, { count: 0 }]);
});

test("Fastify captures app facts at finish and records a blocked request once", async t => {
  const app = Fastify();
  t.after(() => app.close());
  const guard = installFastify(app, options);
  app.get("/", async request => {
    request.refunds = 2;
    return "ok";
  });
  assert.equal((await app.inject("/")).statusCode, 200);
  assert.equal((await app.inject("/")).statusCode, 429);
  assert.deepEqual(guard.events.map(event => event.signals), [{ count: 2 }, { count: 0 }]);
});
