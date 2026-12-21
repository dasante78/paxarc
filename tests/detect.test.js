import test from "node:test";
import assert from "node:assert/strict";
import {PermissionMonitor} from "@paxarc/basic";

const actions = ["keys.create", "billing.edit", "data.export", "roles.edit"];
const config = {service: "test", actions};
const user = {account: "private-user", workspace: "private-workspace"};

test("grouped denials isolate workspaces and accounts and redact both destinations", t => {
  const log = t.mock.method(console, "warn", () => {});
  const sent = t.mock.method(globalThis, "fetch", async () => ({status: 204}));
  const monitor = new PermissionMonitor({...config, webhook: "https://example.test/receive"});
  for (const action of [...actions.slice(0, 3), "unknown", "secret/url", {}, null])
    assert.equal(monitor.denied({...user, action}), undefined);
  for (let i = 0; i < 20; i++) monitor.denied({...user, action: actions[0]});
  monitor.denied({...user, workspace: "other", action: actions[3]});
  monitor.denied({...user, account: "other", action: actions[3]});
  for (const account of ["", "a@example.org", undefined, null, "a".repeat(129)])
    for (const action of actions) monitor.denied({...user, account, action});
  assert.equal(log.mock.callCount(), 0);
  for (const workspace of [user.workspace, user.workspace, "other"])
    for (const action of actions) monitor.denied({...user, workspace, action});
  assert.equal(log.mock.callCount(), 2);
  assert.equal(sent.mock.callCount(), 2);
  for (const [i, call] of sent.mock.calls.entries()) {
    const {body} = call.arguments[1];
    assert.equal(body, log.mock.calls[i].arguments[0]);
    const record = JSON.parse(body);
    assert.deepEqual(Object.keys(record).sort(), ["actions","at","count","event","group","id","service","window_seconds"]);
    assert.equal(record.event, "paxarc.permission_probe");
    assert.deepEqual(record.actions, [...actions].sort());
    assert.equal(record.count, 4);
    assert.equal(record.window_seconds, 60);
    assert.equal(record.group, monitor.groupId({...user, workspace: i ? "other" : user.workspace}));
    assert.ok(!body.includes("private") && !body.includes("secret"));
  }
  assert.notEqual(monitor.groupId(user), new PermissionMonitor(config).groupId(user));
});

test("expiry, retry and cooldown boundaries", t => {
  let now = 0;
  t.mock.method(performance, "now", () => now);
  const log = t.mock.method(console, "warn", () => {});
  const monitor = new PermissionMonitor({...config, threshold: 2});
  const record = (seconds, i) => {
    now = seconds * 1000;
    monitor.denied({...user, action: actions[i]});
  };
  record(0, 0); record(60, 1); record(110, 1);
  assert.equal(log.mock.callCount(), 0);
  record(125, 2); record(184, 0); record(185, 3);
  assert.equal(log.mock.callCount(), 1);
  record(186, 2);
  assert.equal(log.mock.callCount(), 2);
});

test("bounded state, global volume, configuration and log failure", t => {
  for (const bad of [{actions: ["a","a"]}, {actions: ["a","/b"]}, {actions: new Array(4)},
    {actions: Array(33).fill("a")}, {threshold: 1}, {threshold: 5}, {threshold: 2.5}, {service: ""}])
    assert.throws(() => new PermissionMonitor({...config, ...bad}));
  const monitor = new PermissionMonitor({...config, threshold: 2});
  const log = t.mock.method(console, "warn", () => {});
  for (let i = 0; i < 1025; i++)
    monitor.denied({...user, account: String(i), action: actions[0]});
  monitor.denied({...user, account: "0", action: actions[1]});
  assert.equal(log.mock.callCount(), 0);
  for (let i = 0; i < 65; i++)
    for (const action of actions) monitor.denied({workspace: "test", account: String(i), action});
  assert.equal(log.mock.callCount(), 60);
  const fresh = new PermissionMonitor(config);
  log.mock.mockImplementation(() => { throw new Error("unavailable"); });
  for (const action of actions) assert.equal(fresh.denied({...user, action}), undefined);
});
