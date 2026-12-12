import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { SignalSchema, parseFinding, summarize } from "@paxarc/basic/contracts";
import { Pipeline } from "@paxarc/basic/pipeline";

const fixture = new URL("../../../compat/advisory.json", import.meta.url);
const data = JSON.parse(readFileSync(fixture, "utf8"));
const { signals, findings } = data;

test("shared advisory signal contract", () => {
  assert.equal(data.version, 1);
  const schema = new SignalSchema(signals.fields);
  for (const [destination, expected] of Object.entries(signals.projections)) {
    assert.deepEqual(schema.project(signals.values, destination), expected);
  }
  for (const fields of signals.invalid_fields) {
    assert.throws(() => new SignalSchema(fields), TypeError);
  }
  for (const values of signals.invalid_values) {
    for (const destination of Object.keys(signals.projections)) {
      assert.throws(() => schema.project(values, destination), TypeError);
    }
  }
});

test("shared advisory wire findings", () => {
  for (const row of findings.valid) {
    assert.deepEqual(parseFinding(row), { ...findings.defaults, ...row });
  }
  for (const row of findings.invalid) {
    assert.throws(() => parseFinding(row), TypeError);
  }
});

for (const scenario of data.cases) {
  test(`shared advisory pipeline: ${scenario.name}`, async () => {
    const calls = {};
    const stages = scenario.stages.map(({ reply, ...stage }) => ({
      ...stage,
      model: {
        analyze(input) {
          (calls[stage.source] ??= []).push({ ...input });
          input.requests = 0;
          input.risk = 1;
          if (reply === "$error") throw new Error("synthetic error");
          return reply;
        },
      },
    }));
    const pipeline = new Pipeline(stages, {
      strategy: scenario.strategy, maxCalls: scenario.max_calls,
    });
    const event = { ...data.event, ...scenario.event };
    const results = await pipeline.run(event, {
      schema: new SignalSchema(signals.fields),
      values: { ...signals.values },
      window: data.window,
    });
    assert.equal(event.action, scenario.event.action);
    assert.deepEqual(results, scenario.expect.map(row => ({ ...findings.defaults, ...row })));
    assert.equal(summarize(results), scenario.summary);
    const expected = {};
    for (const [source, destination] of Object.entries(scenario.calls)) {
      expected[source] = [{ ...data.core, ...signals.projections[destination] }];
    }
    assert.deepEqual(calls, expected);
  });
}
