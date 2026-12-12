import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { SignalSchema } from "../contracts.js";
import { Pipeline, Statistics } from "../pipeline.js";
import { loadRecipe } from "../recipe.js";

const recipe = JSON.parse(readFileSync(new URL("../../../compat/recipe.json", import.meta.url), "utf8"));
const event = { requests: 90, failures: 0, status: 200, route: "*", reason: "normal" };
const [volume, schedule] = recipe.stages;
const stats = { layer: "1", model: new Statistics() };

test("shared recipe routes the same checks in both SDKs", async () => {
  let calls = 0;
  const model = { analyze: signals => {
    calls++;
    return signals.scheduled_batch ? "normal" : "uncertain";
  } };
  const registry = { volume: stats, schedule: { layer: "1.5", model } };
  const pipeline = loadRecipe(recipe, registry);
  assert.ok(pipeline instanceof Pipeline);
  assert.deepEqual([pipeline.strategy, pipeline.maxCalls, pipeline.timeout], ["cascade", 2, 1.5]);
  assert.equal(calls, 0);
  const schema = new SignalSchema([{ name: "scheduled_batch", kind: "bool" }]);
  const findings = await pipeline.run(event, { schema, values: { scheduled_batch: true } });
  assert.deepEqual(findings.map(f => [f.source, f.label]), [
    ["guard", "normal"], ["volume", "suspicious"], ["schedule", "normal"],
  ]);
  const parallel = loadRecipe({ ...recipe, strategy: "parallel" }, registry);
  assert.deepEqual((await parallel.run(event))[2].evidence, ["condition"]);
  assert.equal(calls, 1);
});

test("only the application binds a remote model, destination and prompt", async () => {
  const calls = [];
  const model = { remoteRequired: true, analyze: (signals, prompt) => {
    calls.push([signals, prompt]);
    return "uncertain";
  } };
  const data = { ...recipe, stages: [{ ...schedule, when: "always" }] };
  const binding = { layer: "1.5", model };
  assert.throws(() => loadRecipe(data, { schedule: binding }), /remote/);
  const reviewer = { ...binding, destination: "remote", prompt: "Check schedule" };
  const pipeline = loadRecipe(data, { schedule: reviewer });
  reviewer.destination = "local";
  assert.equal(calls.length, 0);
  const schema = new SignalSchema([
    { name: "scheduled_batch", kind: "bool" },
    { name: "tier", kind: "str", destinations: ["remote"] },
  ]);
  const values = { scheduled_batch: true, tier: "trial" };
  const findings = await pipeline.run(event, { schema, values });
  assert.equal(findings[1].label, "uncertain");
  assert.equal(calls.length, 1);
  const [[fields, prompt]] = calls;
  assert.ok(!Object.hasOwn(fields, "scheduled_batch"));
  assert.equal(fields.tier, "trial");
  assert.equal(prompt, "Check schedule");
});

test("reject unknown fields, malformed values and duplicate reviewers", () => {
  const reviewer = { layer: "1.5", model: new Statistics() };
  const registry = { volume: stats, schedule: reviewer, alias: reviewer };
  const invalid = [
    null, [], JSON.stringify(recipe),
    ...[
      { schema_version: "2.0" }, { schema_version: 1 }, { strategy: "auto" },
      { max_calls: true }, { max_calls: 0.5 }, { max_calls: 17 }, { timeout: 0 },
      { timeout: Infinity }, { timeout: false }, { stages: {} }, { endpoint: "invalid" },
      { stages: Array(17).fill(schedule) }, { stages: [schedule, schedule] },
      { stages: [schedule, { ...schedule, source: "alias" }] },
    ].map(patch => ({ ...recipe, ...patch })),
  ];
  for (const key of Object.keys(recipe)) {
    const copy = { ...recipe };
    delete copy[key];
    invalid.push(copy, { ...recipe, [key]: undefined });
  }
  for (const row of [
    null, { source: "schedule", layer: "1.5" },
    ...[
      { layer: "1" }, { source: "missing" }, { source: [] }, { when: "sometimes" },
      { prompt: "override" }, { model: "override" }, { endpoint: "override" },
      { destination: "remote" }, { schema: {} }, { signals: {} }, { when: undefined },
      { source: "constructor" }, { ["__proto__"]: {} },
    ].map(patch => ({ ...schedule, ...patch })),
  ]) invalid.push({ ...recipe, stages: [volume, row] });
  for (const data of invalid) assert.throws(() => loadRecipe(data, registry));
});

test("no getters, coercion or proxy traps on recipe or registry keys", () => {
  let reads = 0;
  const read = () => { reads++; return "volume"; };
  const registry = { volume: stats };
  const one = { ...recipe, stages: [volume] };
  for (const stages of [
    Array(1), Object.defineProperty([], 0, { get: read, enumerable: true }),
    [{ ...volume, get source() { return read(); } }],
    [{ ...volume, source: { toString: read } }],
    [new Proxy(volume, { getPrototypeOf: read })],
  ]) assert.throws(() => loadRecipe({ ...recipe, stages }, registry));
  assert.throws(() => loadRecipe(one, { get volume() { return read(); } }));
  assert.throws(() => loadRecipe(one, Object.create(registry)));
  assert.equal(reads, 0);
});

test("zero budget and empty recipe", async () => {
  const empty = loadRecipe({ ...recipe, stages: [] }, {});
  assert.equal((await empty.run(event)).length, 1);
  const pipeline = loadRecipe({ ...recipe, max_calls: 0, stages: [volume] }, { volume: stats });
  assert.deepEqual((await pipeline.run(event))[1].evidence, ["budget"]);
});
