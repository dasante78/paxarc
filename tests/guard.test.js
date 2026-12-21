import test from "node:test";
import assert from "node:assert/strict";
import {installDecoy, SessionGuard} from "@paxarc/basic";

const scope = {account: "member", workspace: "team", client: "session"};
const config = {service: "fixture", actions: ["one","two"], threshold: 2, identify: r => r};
const collect = (guard, client = scope) => guard._observe(guard._jobOwner(client), undefined, "synthetic");

test("rolling evidence, fixed expiry, release and isolation", t => {
  let now = 0;
  t.mock.method(performance, "now", () => now);
  t.mock.method(console, "warn", () => {});
  for (const first of [true, false]) {
    now = 0;
    const guard = new SessionGuard({...config, mode: "enforce"});
    if (first) collect(guard); else guard.denied(scope,"one");
    now = 60000;
    guard.denied(scope,"two");
    if (first) guard.denied(scope,"one"); else collect(guard);
    assert.equal(guard.blocked(scope), false);
    if (first) collect(guard); else guard.denied(scope,"one");
    assert.equal(guard.blocked(scope), true);
    for (const key of Object.keys(scope))
      assert.equal(guard.blocked({...scope, [key]:"other"}), false);
    now = 359999;
    guard.denied(scope,"one");
    collect(guard);
    assert.equal(guard.blocked(scope), true);
    now++;
    assert.equal(guard.blocked(scope), false);
    guard.denied(scope,"two");
    assert.equal(guard.blocked(scope), false);
    guard.denied(scope,"one");
    collect(guard);
    assert.equal(guard.release(scope), true);
    assert.equal(guard.blocked(scope), false);
    assert.equal(guard.release(scope), false);
  }
});

test("missing context, invalid options and private lookup failures", t => {
  const log = t.mock.method(console, "warn", () => {});
  assert.throws(() => new SessionGuard({...config, mode:"true"}));
  assert.throws(() => new SessionGuard({...config, identify:async () => scope}));
  const guard = new SessionGuard(config);
  assert.throws(() => installDecoy({service:"fixture", path:"/fixture", guard}));
  assert.throws(() => guard.release({}));
  assert.equal(guard.blocked(null), false);
  assert.equal(guard.blocked(null), false);
  assert.equal(log.mock.callCount(), 1);
  const strict = new SessionGuard({...config, mode:"enforce", identify:() => {throw Error("private");}});
  assert.equal(strict.blocked(scope), true);
  assert.ok(!JSON.stringify(log.mock.calls.map(c => c.arguments)).includes("private"));
});

test("full store preserves earlier clients even if logs are unavailable", t => {
  t.mock.method(console, "warn", () => {throw Error("busy");});
  const guard = new SessionGuard({...config, mode:"enforce"});
  for (let i=0; i<513; i++) {
    const current = {...scope, client:String(i)};
    collect(guard,current);
    guard.denied(current,"one");
    guard.denied(current,"two");
  }
  assert.equal(guard.blocked({...scope,client:"0"}), true);
  assert.equal(guard.blocked({...scope,client:"512"}), false);
});
