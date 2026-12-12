import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import test from "node:test";
import { SignalSchema } from "../contracts.js";
import { Pipeline, ReviewInbox, Statistics } from "../pipeline.js";

const event = Object.freeze({
  requests: 50, failures: 1, status: 200, route: "/account", reason: "normal",
  actor: "private", action: "allow", signals: { logged: 2 },
});
const schema = new SignalSchema([
  { name: "logged", kind: "int", destinations: ["log"] },
  { name: "trusted", kind: "bool" },
  { name: "tier", kind: "str", destinations: ["remote"] },
  { name: "risk", kind: "float", destinations: ["remote", "local"] },
]);
const stage = (source, analyze, options = {}) => ({ layer: "1", source, model: { analyze }, ...options });
const normal = () => "normal";
const labels = findings => findings.map(f => f.label);

test("Statistics flags three standard deviations above the mean, inclusively", () => {
  const stats = new Statistics();
  assert.equal(stats.analyze({ requests: 84 }), "normal");
  assert.equal(stats.analyze({ requests: 85 }), "suspicious");
  assert.equal(new Statistics(7, 2).analyze({ requests: 13 }), "suspicious");
  for (const args of [[NaN], [Infinity], ["1"], [0, 0], [0, -1], [0, Infinity]]) {
    assert.throws(() => new Statistics(...args));
  }
});

test("guard evidence remains immutable when a reviewer disagrees", async () => {
  const pipeline = new Pipeline([stage("check", normal, { when: "flagged" })]);
  for (const reason of ["ownership", "auth_failure", "auth_limit", "rate_limit"]) {
    const input = { ...event, reason, action: "would_block" };
    const findings = await pipeline.run(input);
    assert.deepEqual(findings, [
      { schema_version: "1.0", layer: "0", source: "guard", label: "suspicious",
        evidence: [reason], score: null, recommendation: "none" },
      { schema_version: "1.0", layer: "1", source: "check", label: "normal",
        evidence: [], score: null, recommendation: "none" },
    ]);
    assert.ok(Object.isFrozen(findings) && findings.every(f => Object.isFrozen(f) && Object.isFrozen(f.evidence)));
    assert.equal(input.action, "would_block");
  }
});

test("empty pipeline, unknown reason, reset and zero budget", async () => {
  assert.deepEqual(labels(await new Pipeline([]).run(event)), ["normal"]);
  let calls = 0;
  const stages = [stage("review", () => { calls++; return "normal"; })];
  const pipeline = new Pipeline(stages, { maxCalls: 0 });
  const [guard, result] = await pipeline.run({ ...event, reason: "private" });
  assert.equal(guard.label, "unavailable");
  assert.deepEqual(guard.evidence, ["unknown_reason"]);
  assert.deepEqual(result.evidence, ["budget"]);
  const reset = await new Pipeline(stages).run({ ...event, reason: "reset" });
  assert.deepEqual(labels(reset), ["skipped", "skipped"]);
  assert.deepEqual(reset.map(f => f.evidence), [["reset"], ["reset"]]);
  assert.equal(calls, 0);
});

for (const strategy of ["cascade", "parallel"]) {
  test(`${strategy} snapshots values and isolates destinations through the inbox`, async () => {
    const inbox = new ReviewInbox({ flaggedOnly: false });
    const calls = [];
    const model = {
      analyze(signals, prompt, signal) {
        calls.push([{ ...signals }, prompt, signal.aborted]);
        signals.risk = 1;
        signals.requests = 0;
        return "normal";
      },
    };
    const stages = [
      { layer: "1.5", source: "local", model },
      { layer: "2", source: "remote", model: { ...model, remoteRequired: true },
        destination: "remote", prompt: "Review usage" },
    ];
    const pipeline = new Pipeline(stages, { strategy });
    stages[1].destination = "local";
    const values = { logged: 7, trusted: false, tier: "pro", risk: 0.7 };
    const input = { ...event };
    assert.ok(inbox.submit(input, values, schema, 45));
    values.risk = 0;
    input.requests = 3;
    assert.deepEqual(calls, []);
    const batches = await inbox.drain(pipeline);
    assert.ok(Object.isFrozen(batches));
    assert.deepEqual(labels(batches[0]), ["normal", "normal", "normal"]);
    const base = { requests: 50, failures: 1, status: 200, sensitive: true, window: 45, risk: 0.7 };
    assert.deepEqual(calls, [
      [{ ...base, trusted: false }, "Review this event", false],
      [{ ...base, tier: "pro" }, "Review usage", false],
    ]);
    assert.deepEqual(event.signals, { logged: 2 });
  });
}

test("invalid inputs fail before calls or enqueue", async () => {
  let calls = 0;
  const pipeline = new Pipeline([stage("check", () => { calls++; return "normal"; })]);
  const inbox = new ReviewInbox({ flaggedOnly: false });
  for (const options of [
    { values: { tier: "pro" } }, { schema, values: { tier: false } }, { schema: {} },
    { window: 0 }, { window: true }, { window: 3601 },
  ]) {
    await assert.rejects(pipeline.run(event, options));
    assert.throws(() => inbox.submit(event, options.values, options.schema, options.window));
  }
  for (const bad of [{ requests: "private" }, { failures: null }, { status: 1.5 }, { route: [] }, { reason: 0 }]) {
    await assert.rejects(pipeline.run({ ...event, ...bad }));
  }
  assert.equal(calls, 0);
  assert.equal(inbox.pending, 0);
});

test("a local reviewer that starts requiring the network cannot receive local fields", async () => {
  let calls = 0;
  const source = stage("local", () => { calls++; return "normal"; });
  const pipeline = new Pipeline([source]);
  source.model.remoteRequired = true;
  const findings = await pipeline.run(event, { schema, values: { trusted: true } });
  assert.deepEqual(findings[1].evidence, ["review_failed"]);
  assert.equal(calls, 0);
});

test("cascade keeps the last non-skipped opinion and all earlier flags", async () => {
  const pipeline = new Pipeline([
    stage("first", () => "uncertain"),
    stage("skip", normal, { when: "flagged" }),
    stage("second", () => "suspicious", { when: "uncertain" }),
    stage("third", normal, { when: "flagged" }),
    stage("fourth", normal, { when: "flagged" }),
    stage("last", normal),
  ]);
  const findings = await pipeline.run(event);
  assert.deepEqual(labels(findings), ["normal", "uncertain", "skipped", "suspicious", "normal", "normal", "skipped"]);
  assert.deepEqual(findings[2].evidence, ["condition"]);
  assert.deepEqual(findings.at(-1).evidence, ["budget"]);
});

test("parallel uses guard-only conditions and preserves order when the first finishes last", async () => {
  const calls = [];
  let release;
  const pipeline = new Pipeline([
    stage("first", () => new Promise(resolve => { calls.push(1); release = resolve; })),
    stage("second", () => { calls.push(2); release("uncertain"); return "suspicious"; }),
    stage("skip1", normal, { when: "uncertain" }),
    stage("skip2", normal, { when: "flagged" }),
    stage("last", normal),
  ], { strategy: "parallel", maxCalls: 2 });
  const findings = await pipeline.run(event);
  assert.deepEqual(calls, [1, 2]);
  assert.deepEqual(labels(findings), ["normal", "uncertain", "suspicious", "skipped", "skipped", "skipped"]);
  assert.deepEqual(findings.slice(3).map(f => f.evidence), [["condition"], ["condition"], ["budget"]]);
});

test("failed calls consume budget without disclosing errors or invoking uncertain fallbacks", async () => {
  for (const [analyze, code] of [
    [() => "block", "invalid_label"], [() => null, "invalid_label"], [() => ["normal"], "invalid_label"],
    [() => "skipped", "invalid_label"], [() => "unavailable", "invalid_label"],
    [() => { throw Error("private"); }, "review_failed"],
    [async () => { throw Error("private"); }, "review_failed"],
  ]) {
    const findings = await new Pipeline([
      stage("broken", analyze), stage("skip", normal, { when: "uncertain" }),
      stage("next", normal), stage("last", normal),
    ], { maxCalls: 2 }).run(event);
    assert.deepEqual(labels(findings), ["normal", "unavailable", "skipped", "normal", "skipped"]);
    assert.deepEqual(findings[1].evidence, [code]);
    assert.deepEqual(findings[4].evidence, ["budget"]);
    assert.doesNotMatch(JSON.stringify(findings), /private/);
  }
});

test("timeout signals abort and keeps capacity occupied until an ignoring reviewer settles", async () => {
  let signal, rejectLate;
  const pipeline = new Pipeline([stage("slow", (_signals, _prompt, abort) => {
    if (signal) return "normal";
    signal = abort;
    return new Promise((_, reject) => { rejectLate = reject; });
  })], { maxCalls: 1, timeout: 0.03 });
  const first = pipeline.run(event);
  assert.deepEqual((await pipeline.run(event))[1].evidence, ["capacity"]);
  const result = (await first)[1];
  assert.equal(result.label, "unavailable");
  assert.deepEqual(result.evidence, ["timeout"]);
  assert.ok(signal.aborted);
  assert.deepEqual((await pipeline.run(event))[1].evidence, ["capacity"]);
  rejectLate(Error("private"));
  await setImmediate();
  assert.equal((await pipeline.run(event))[1].label, "normal");
});

test("cooperative abort never changes timeout to review_failed", async () => {
  const pipeline = new Pipeline([stage("abort", (_signals, _prompt, signal) =>
    new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason), { once: true })))],
  { maxCalls: 1, timeout: 0.01 });
  assert.deepEqual((await pipeline.run(event))[1].evidence, ["timeout"]);
  assert.deepEqual((await pipeline.run(event))[1].evidence, ["timeout"]);
});

test("inbox filters resets and ordinary events, drops newest first and drains FIFO at most once", async () => {
  const inbox = new ReviewInbox({ maxPending: 2 });
  const pipeline = new Pipeline([]);
  assert.equal(inbox.submit(event), false);
  assert.equal(inbox.submit({ ...event, reason: "reset" }), false);
  assert.equal(inbox.dropped, 0);
  assert.ok(inbox.submit({ ...event, reason: "ownership" }));
  assert.ok(inbox.submit({ ...event, reason: "auth_limit" }));
  assert.equal(inbox.submit({ ...event, reason: "rate_limit" }), false);
  assert.equal(inbox.pending, 2);
  assert.equal(inbox.dropped, 1);
  assert.deepEqual((await inbox.drain(pipeline, { limit: 1 }))[0][0].evidence, ["ownership"]);
  assert.equal(inbox.pending, 1);
  const batches = await Promise.all([inbox.drain(pipeline), inbox.drain(pipeline)]);
  assert.deepEqual(batches.flat().map(batch => batch[0].evidence), [["auth_limit"]]);
  assert.equal(inbox.pending, 0);
  assert.equal(inbox.dropped, 1);
});

test("inbox defaults to 32 per drain and excludes new submissions from a running batch", async () => {
  const inbox = new ReviewInbox({ flaggedOnly: false });
  assert.equal(inbox.maxPending, 256);
  assert.equal(inbox.submit({ ...event, reason: "reset" }), false);
  for (let i = 0; i < 33; i++) inbox.submit(event);
  assert.equal((await inbox.drain(new Pipeline([]))).length, 32);
  const add = () => { inbox.submit(event); return "normal"; };
  assert.equal((await inbox.drain(new Pipeline([stage("add", add)]))).length, 1);
  assert.equal(inbox.pending, 1);
});

test("the queue retains only reduced event fields and reviewer-approved facts", async () => {
  const inbox = new ReviewInbox({ flaggedOnly: false });
  inbox.submit(event, { logged: 4, trusted: false, tier: "pro" }, schema, 45);
  class Capture extends Pipeline {
    run(reduced, options) {
      assert.deepEqual(reduced, {
        route: "sensitive", reason: "normal", requests: 50, failures: 1, status: 200,
      });
      assert.deepEqual(options.values, { trusted: false, tier: "pro" });
      assert.equal(options.window, 45);
      return super.run(reduced, options);
    }
  }
  assert.equal((await inbox.drain(new Capture([]))).length, 1);
});

test("configuration and bounds are checked before use", async () => {
  const valid = stage("check", normal);
  const network = { remoteRequired: true, analyze: normal };
  assert.throws(() => new Pipeline([{ ...valid, model: network }]), /remote/);
  for (const option of [
    { layer: "0" }, { layer: "5" }, { layer: 1 }, { source: "bad source" }, { model: null },
    { model: { analyze: normal, remoteRequired: 1 } }, { destination: "log" },
    { when: "invalid" }, { prompt: "" }, { prompt: "a".repeat(4097) }, { dest: "remote" },
  ]) assert.throws(() => new Pipeline([{ ...valid, ...option }]));
  for (const stages of [null, {}, [null], Array(1), Array(17).fill(valid)]) {
    assert.throws(() => new Pipeline(stages));
  }
  for (const options of [
    { maxCalls: -1 }, { maxCalls: true }, { maxCalls: 17 }, { maxCalls: 0.1 },
    { timeout: 0 }, { timeout: true }, { timeout: 61 }, { timeout: NaN },
    { timeout: Infinity }, { strategy: "unknown" }, { max_calls: 0 },
  ]) assert.throws(() => new Pipeline([], options));
  const inbox = new ReviewInbox();
  assert.throws(() => new ReviewInbox(1));
  assert.throws(() => new ReviewInbox({ max_pending: 1 }));
  assert.throws(() => new ReviewInbox({ flaggedOnly: 1 }));
  await assert.rejects(inbox.drain({}));
  for (const bad of [true, 0, -1, 10001, 1.2]) {
    assert.throws(() => new ReviewInbox({ maxPending: bad }));
    await assert.rejects(inbox.drain(new Pipeline([]), { limit: bad }));
  }
});
