import assert from "node:assert/strict";
import {test} from "node:test";
import {execFileSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {Extensions, PermissionMonitor, RedisGuard, installDecoy} from "../sdk/js/index.js";

const service = "orders";

test("decoys, monitors and guard publish the same v1 envelope", () => {
  const src = fileURLToPath(new URL("./extension-scenario.mjs", import.meta.url));
  const events = JSON.parse(execFileSync(process.execPath, [src], {stdio: ["ignore", "pipe", "pipe"]}));
  assert.equal(events.length, 14);
  assert.equal(new Set(events.map(e => e.id)).size, 14);
  assert.ok(events.every(e => e.version === 1 && e.service === service && !e.errors.length));
  assert.equal(events[0].correlation.timeline_id, events[1].correlation.timeline_id);
  assert.deepEqual(events[1].matches, ["ledger-read"]);
  assert.equal(events.at(-3).decision, "would_block");
  assert.equal(events.at(-2).decision, "no_veto");
  assert.doesNotMatch(JSON.stringify(events), /private-|mtk_|ref=|example-only/);
});

for (const mode of ["observe", "enforce"]) {
  test(mode + " never grants access and isolates thrown errors and invalid decisions", async () => {
    const broken = e => { e.evidence = {}; throw new Error("private-failure"); };
    const events = [];
    const ext = new Extensions({service, mode})
      .detector("fault", broken)
      .detector("export", e => e.evidence.operation === "export")
      .policy("bad", () => Promise.reject(new Error("private-failure")))
      .policy("never", () => false)
      .destination("offline", async e => broken(e))
      .destination("capture", e => events.push(e));
    assert.equal(ext.blocked("export"), mode === "enforce");
    assert.ok(await ext.flush());
    assert.deepEqual(events[0].errors, ["detector.fault", "policy.bad"]);
    assert.deepEqual(events[0].matches, ["export"]);
    assert.deepEqual(events[0].vetoes, []);
    assert.doesNotMatch(JSON.stringify(events), /private-failure/);
    assert.equal(ext.stats().destinations.offline.errors, 1);
    assert.equal(ext.stats().failures["policy.bad"], 1);
    const rules = new Extensions({service, mode})
      .policy("stop", e => e.evidence.operation === "export")
      .policy("other", () => false);
    assert.equal(rules.blocked("export"), mode === "enforce");
    assert.equal(rules.blocked("read"), false);
    assert.equal(new Extensions({service, mode}).detector("fault", broken).blocked("export"), false);
  });
}

test("bounded, independent queues, no recursive delivery", async () => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const events = [];
  const ext = new Extensions({service}).destination("slow", () => gate)
    .destination("fast", e => { events.push(e); ext.test(); });
  for (let i = 0; i < 33; i++) ext.test();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(await ext.flush(0.01), false);
  assert.deepEqual(ext.stats().destinations.slow, {pending: 32, dropped: 1, errors: 0});
  assert.equal(events.length, 32);
  release();
  assert.ok(await ext.flush());
  ext.test();
  assert.ok(await ext.flush());
  assert.equal(events.length, 33);
});

test("an offline shared guard keeps its veto even if a destination fails", async () => {
  const events = [];
  const extensions = new Extensions({service})
    .destination("offline", () => { throw new Error("private-detail"); })
    .destination("capture", e => events.push(e));
  const guard = new RedisGuard({
    redis: {async eval() { throw new Error("offline"); }},
    service, extensions, secret: "ab".repeat(32), mode: "enforce", threshold: 2, actions: ["read", "write"],
    identify: () => ({workspace: "private-team", account: "private-user", client: "private-session"}),
  });
  assert.ok(await guard.blocked({}));
  assert.ok(await extensions.flush());
  assert.equal(events[0].type, "paxarc.contain_unavailable");
  assert.doesNotMatch(JSON.stringify(events), /private-|offline/);
  assert.equal(extensions.stats().destinations.offline.errors, 1);
});

test("validated service, startup registration, bounded labels and static text", () => {
  assert.throws(() => new Extensions({service, mode: "allow"}));
  const extensions = new Extensions({service});
  for (const name of ["../file", "a".repeat(21), "", "bad.name"])
    assert.throws(() => extensions.detector(name, Boolean));
  for (const data of [{}, {value: "https://invalid"}, {value: ["nested"]}, {value: "x".repeat(161)}])
    assert.throws(() => extensions.decoy("page", {title: "Page", data}));
  assert.throws(() => new PermissionMonitor({service: "wrong", extensions, actions: ["read", "write"], threshold: 2}));
  assert.throws(() => extensions.detector("async", async () => true));
  for (let n = 0; n < 16; n++) extensions.detector("rule-" + n, () => false);
  assert.throws(() => extensions.detector("extra", Boolean));
  extensions.policy("rule-0", () => false);
  assert.throws(() => extensions.policy("rule-0", Boolean));
  for (const args of [["bad label"], ["export", ["a", "a"]], ["export", ["a/b"]]])
    assert.throws(() => extensions.blocked(...args));
  installDecoy({service, path: "/fixture", extensions});
  assert.throws(() => extensions.destination("late", () => {}));
});
