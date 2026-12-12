// Replay identical schedules against the Node core, without a network listener.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createEngine } from "../sdk/js/engine.js";

const { workload, report } = JSON.parse(readFileSync(0, "utf8"));
assert.equal(workload.length, 220);
assert.equal(report.runs.length, 30);
let checked = 0;
for (const { config, indices } of report.runs) {
  const [limit, failures, window] = config.split("/").map(Number);
  for (const [i, test] of workload.entries()) {
    assert.equal(test.id, report.cases[i].id);
    let now, decision;
    const guard = createEngine({
      mode: report.mode, limit, failures, window,
      principal: r => test.identity ? r.user : null,
      denied: r => r.denied,
      sensitive: test.separate ? ["/session"] : [],
      clock: () => now,
      logger: { warn() {}, error() {} },
    });
    for (const request of test.steps) {
      now = request.second;
      decision = guard.begin(request, request.path, "192.0.2.1");
      decision.record(decision.status || request.status);
    }
    const { action, reason, status, retry } = guard.events.at(-1);
    assert.deepEqual({ action, reason, status, retry, called: !decision.status },
      report.observations[indices[i]], `${config} / ${test.id}`);
    checked++;
  }
}
console.log(checked, "final decisions agree across Python ASGI and Node core");
