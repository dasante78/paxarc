import test from "node:test";
import assert from "node:assert/strict";
import {DecoyKey, installDecoy, recoveryNotice} from "@paxarc/basic";
import {alerts} from "../sdk/js/alerts.js";

const config = {path: "/fixture-only", service: "fixture"};
test("file warnings are opt-in, bounded and independent of decoy visits", t => {
  for (const option of [{decoyFiles: "false"}, {fileProbeAlerts: 1}])
    assert.throws(() => installDecoy({...config, ...option}));
  let now = 0, delegated = 0;
  t.mock.method(performance, "now", () => now);
  const log = t.mock.method(console, "warn", () => {});
  const sent = t.mock.method(globalThis, "fetch", async () => ({status: 204}));
  const handler = installDecoy({...config, decoyFiles: true, fileProbeAlerts: true,
    timelines: true, webhook: "https://example.test/receiver"});
  const probe = () => handler({method: "GET", url: "/.env.production?secret=private-value"},
    {}, () => ++delegated);
  for (let i = 0; i < 2; i++) {
    probe();
    handler({method: "GET", url: config.path + "?record=config.json"}, {writeHead() {}, end() {}});
  }
  now = 60000;
  probe();
  assert.equal(delegated, 3);
  assert.equal(log.mock.callCount(), 4);
  const bodies = sent.mock.calls.map(call => call.arguments[1].body);
  assert.deepEqual(bodies.map(body => JSON.parse(body).event),
    ["paxarc.file_probe", "paxarc.file", "paxarc.file_probe"]);
  assert.ok(!bodies.join("").includes("private-value"));
  assert.ok(!("path" in JSON.parse(bodies[0])) && !("timeline" in JSON.parse(bodies[0])));
  now += 60000;
  log.mock.mockImplementation(() => { throw new Error("log unavailable"); });
  assert.equal(probe(), 4);
});

test("decoy markers are placement-specific, redacted and bounded", t => {
  let now = 0;
  t.mock.method(performance, "now", () => now);
  const log = t.mock.method(console, "warn", () => {});
  const sent = t.mock.method(globalThis, "fetch", async () => ({status: 204}));
  const options = {service: "fixture", seed: "aa".repeat(32), placement: "vault"};
  const key = new DecoyKey({...options, webhook: "https://example.test/receiver"});
  assert.equal(key.value, new DecoyKey(options).value);
  assert.notEqual(key.value, new DecoyKey({...options, placement: "other"}).value);
  assert.notEqual(key.value, new DecoyKey({...options, service: "other"}).value);
  assert.notEqual(new DecoyKey(config).value, new DecoyKey(config).value);
  for (const bad of [{seed: "wrong"}, {placement: "a/b"}, {service: ""}])
    assert.throws(() => new DecoyKey({...options, ...bad}));
  assert.throws(() => installDecoy({...config, completionAlerts: "false"}));
  assert.throws(() => installDecoy({...config, decoyKey: "private-value"}));
  for (const value of [undefined, null, [], "é".repeat(key.value.length), "wrong"])
    assert.equal(key.observeRejected(value), undefined);
  assert.equal(log.mock.callCount(), 0);
  for (let i = 0; i < 10; i++) assert.equal(key.observeRejected(key.value), undefined);
  now = 60000;
  key.observeRejected(key.value);
  assert.equal(log.mock.callCount(), 2);
  assert.equal(sent.mock.callCount(), 2);
  for (const [i, call] of sent.mock.calls.entries()) {
    const {body} = call.arguments[1];
    assert.equal(body, log.mock.calls[i].arguments[0]);
    assert.equal(JSON.parse(body).resource, "vault");
    assert.ok(!body.includes(key.value) && !body.includes(options.seed));
  }
  now = 120000;
  log.mock.mockImplementation(() => { throw new Error("log unavailable"); });
  assert.equal(key.observeRejected(key.value), undefined);
});
function post(handler, action, headers = {}) {
  let status, data;
  handler({method: "POST", url: config.path, headers: {"x-recovery-action": action, ...headers}}, {
    writeHead(code) { status = code; },
    end(body) { data = JSON.parse(body); },
  });
  return {status, data};
}

test("validates operator configuration and builds a private notice", () => {
  for (const path of [undefined, "/", "/../api", "//host", "api", "/a?b", "/a/"])
    assert.throws(() => installDecoy({...config, path}));
  assert.throws(() => installDecoy({...config, noticePath: config.path}));
  for (const webhook of ["http://example.test", "https://a:b@example.test", "file:///x"])
    assert.throws(() => installDecoy({...config, webhook}));
  assert.throws(() => installDecoy({...config, service: "line\nbreak"}));
  assert.equal(recoveryNotice(config.path).recovery, config.path);
});

test("expires old games and bounds live sessions", t => {
  let now = 0, token;
  t.mock.method(performance, "now", () => now);
  const handler = installDecoy(config);
  for (let i = 0; i < 257; i++) {
    now = i * 1000;
    const result = post(handler, "start");
    if (!i) token = result.data.token;
    assert.equal(result.status, i < 256 ? 200 : 429);
  }
  now = 600000;
  assert.equal(post(handler, "move", {"x-recovery-round": token, "x-recovery-cell": "1"}).status, 409);
  assert.equal(post(handler, "start").status, 200);
});

test("coalesces early alerts and keeps a separate slot for attempted use", async t => {
  const log = t.mock.method(console, "warn", () => {});
  const calls = t.mock.method(globalThis, "fetch", async () => { throw new Error("private"); });
  const send = alerts(config.service, config.path, "https://example.test/private");
  for (const type of ["visit", "play", "canary"])
    for (let i = 0; i < 2; ++i) send("paxarc." + type, "fixture");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.mock.callCount(), 3);
  const requests = calls.mock.calls.map(c => c.arguments[1]);
  assert.deepEqual(requests.map(r => JSON.parse(r.body).event), ["paxarc.visit", "paxarc.play", "paxarc.canary"]);
  assert.ok(requests.every(r => r.redirect === "error"));
  const messages = log.mock.calls.map(c => c.arguments[0]).join(" ");
  assert.match(messages, /busy/);
  assert.match(messages, /delivery failed/);
  assert.doesNotMatch(messages, /private/);
});

test("ticket lifetime, limits and notice settings are independent", t => {
  for (const option of [null, 1, "false"]) {
    assert.throws(() => installDecoy({...config, labyrinth: option}));
    assert.throws(() => installDecoy({...config, honeypots: option}));
  }
  let now = 0;
  t.mock.method(performance, "now", () => now);
  const log = t.mock.method(console, "warn", () => {});
  const handler = installDecoy({...config, honeypots: true});
  function issue() {
    let result;
    handler({method: "GET", url: config.path + "?record=export"}, {
      writeHead(status) { assert.equal(status, 200); },
      end(body) { result = JSON.parse(body); }
    });
    return result.ticket;
  }
  const old = issue();
  now = 120000;
  assert.equal(post(handler, "verify", {"x-recovery-ticket": old}).status, 403);
  assert.equal(log.mock.callCount(), 1);
  const fresh = issue();
  for (let i = 0; i < 2; i++)
    assert.equal(post(handler, "verify", {"x-recovery-ticket": fresh}).status, 403);
  assert.equal(log.mock.callCount(), 3);
  assert.equal(JSON.parse(log.mock.calls[2].arguments[0]).event, "paxarc.honeypot");
});

test("legacy option preserves existing alert rules without duplicates", t => {
  assert.throws(() => installDecoy({...config, honeypots: false, honeytokens: true}), /only one/);
  assert.throws(() => installDecoy({...config, honeytokens: "false"}));
  const log = t.mock.method(console, "warn", () => {});
  const handler = installDecoy({...config, honeytokens: true});
  let ticket;
  handler({method: "GET", url: config.path + "?record=backup"}, {
    writeHead(status) { assert.equal(status, 200); },
    end(body) { ticket = JSON.parse(body).ticket; },
  });
  for (let i = 0; i < 2; i++)
    assert.equal(post(handler, "verify", {"x-recovery-ticket": ticket}).status, 403);
  const messages = log.mock.calls.map(c => c.arguments[0]);
  assert.deepEqual(messages.map(m => JSON.parse(m).event), ["paxarc.visit", "paxarc.honeytoken"]);
  assert.ok(!messages.join(" ").includes(ticket));
});

test("ghost routes are distinct bounded literals and never consume the caller's body", t => {
  for (const ghostPaths of ["/text", [config.path], ["/notice"], ["/dup", "/dup"], ["/wild/*"],
      ["/a/"], ["//host"], ["/a?x"], Array.from({length: 9}, (_, i) => "/g" + i)])
    assert.throws(() => installDecoy({...config, noticePath: "/notice", ghostPaths}));
  assert.throws(() => installDecoy({...config, changelog: "false"}));
  const log = t.mock.method(console, "warn", () => {});
  const paths = Array.from({length: 8}, (_, i) => "/g" + i);
  const handle = installDecoy({...config, ghostPaths: paths});
  paths.push("/live");
  let passed = 0;
  const res = {writeHead(code) { assert.equal(code, 410); }, end() {}};
  handle({method: "GET", url: "/live"}, res, () => passed++);
  handle({method: "POST", url: "/g7", get body() { throw new Error("no body access"); }}, res);
  assert.equal(passed, 1);
  assert.equal(log.mock.callCount(), 1);
  assert.equal(JSON.parse(log.mock.calls[0].arguments[0]).method, "POST");
});

test("only live server-issued references can join a bounded timeline", async t => {
  const {timelines} = await import("../sdk/js/timeline.js");
  assert.throws(() => installDecoy({...config, timelines: "false"}));
  let now = 0;
  t.mock.method(performance, "now", () => now);
  const append = timelines();
  const ref = append({});
  for (let i = 0; i < 255; i++) append({});
  assert.equal(append({}, ref), ref);
  append({});
  assert.notEqual(append({}, ref), ref);
  const recent = append({});
  now = 600000;
  assert.notEqual(append({}, recent), recent);
});

test("operator alert probe logs the outgoing body and waits for receiver status", async t => {
  const {checkAlert} = await import("../sdk/js/alerts.js");
  const log = t.mock.method(console, "warn", () => {});
  let status = 204;
  const calls = t.mock.method(globalThis, "fetch", async () => ({status}));
  for (const code of [204, 503]) {
    status = code;
    assert.equal(await checkAlert("fixture", config.path, "https://example.test/private"), code);
    const req = calls.mock.calls.at(-1).arguments[1];
    assert.equal(req.redirect, "error");
    assert.equal(req.body, log.mock.calls.at(-1).arguments[0]);
    assert.equal(JSON.parse(req.body).test, true);
    assert.ok(!req.body.includes("private"));
  }
});

test("contain expiry and redacted job delivery", t => {
  assert.throws(() => installDecoy({...config, contain: "false"}));
  let now = 0;
  t.mock.method(performance, "now", () => now);
  t.mock.method(console, "warn", () => {});
  const sent = t.mock.method(globalThis, "fetch", async () => ({status: 204}));
  const handler = installDecoy({...config, contain: true, webhook: "https://example.test/receiver"});
  function post(action, job) {
    let status;
    const headers = {"x-recovery-action":action, "x-recovery-job":job};
    return handler({url:config.path, method:"POST", headers}, {
      writeHead(s) { status = s; }, end(body) { return {status, ...JSON.parse(body)}; }
    });
  }
  const {job} = post("stage-archive");
  now = 119999;
  assert.equal(post("status", job).state, "packing");
  now++;
  assert.equal(post("collect", job).status, 404);
  const bodies = sent.mock.calls.map(c => c.arguments[1].body);
  assert.deepEqual(bodies.map(b => JSON.parse(b).event), ["paxarc.job_start", "paxarc.job_progress"]);
  assert.ok(!bodies.join("").includes(job));
});

test("tarpit validates options, delays decoy and probe routes, and falls back when full", async t => {
  t.mock.method(console, "warn", () => {});
  for (const bad of [
    {tarpitSeconds: "1"}, {tarpitSeconds: true}, {tarpitSeconds: -1}, {tarpitSeconds: 16}, {tarpitSeconds: NaN},
    {tarpitMaxConcurrent: "5"}, {tarpitMaxConcurrent: 1.5}, {tarpitMaxConcurrent: 0}, {tarpitMaxConcurrent: 501},
  ])
    assert.throws(() => installDecoy({...config, ...bad}));

  const handler = installDecoy({
    ...config,
    noticePath: "/notice",
    ghostPaths: ["/retired"],
    fileProbeAlerts: true,
    tarpitSeconds: 0.08,
    tarpitMaxConcurrent: 2,
  });

  function call(url) {
    const start = performance.now();
    return new Promise(resolve => {
      const done = (status) => resolve({status, ms: performance.now() - start});
      const res = {
        status: 0,
        writeHead(code) { this.status = code; },
        end() { done(this.status); },
      };
      handler({method: "GET", url, headers: {}}, res, () => done(200));
    });
  }

  // Normal route is not delayed.
  const normal = await call("/health");
  assert.equal(normal.status, 200);
  assert.ok(normal.ms < 40);

  // Concurrency cap=2: 3 concurrent decoy requests delay 2 and immediately serve the 3rd.
  const results = await Promise.all([call(config.path), call("/notice"), call("/retired")]);
  const times = results.map(r => r.ms).sort((a, b) => a - b);
  assert.ok(times[0] < 40, `expected immediate fallback, got ${times[0]}ms`);
  assert.ok(times[1] >= 60 && times[2] >= 60, `expected delayed requests, got ${times}`);

  // Probe route is delayed when cap has room again.
  const probe = await call("/.env");
  assert.equal(probe.status, 200);
  assert.ok(probe.ms >= 60);
});

test("decoyEnv embeds DecoyKey tripwire and recursiveTree is deterministic and bounded", t => {
  t.mock.method(console, "warn", () => {});
  for (const bad of [{decoyEnv: "true"}, {recursiveTree: 1}])
    assert.throws(() => installDecoy({...config, ...bad}));

  // Default off: .env, credentials.json and tree return 404 when records are active.
  const plain = installDecoy({...config, decoyFiles: true});
  for (const name of [".env", "credentials.json", "tree"]) {
    let status;
    plain({method: "GET", url: config.path + "?record=" + name, headers: {}}, {
      writeHead(code) { status = code; }, end() {},
    });
    assert.equal(status, 404);
  }

  const key = new DecoyKey({service: "fixture", seed: "bc".repeat(32)});
  const handler = installDecoy({
    ...config, decoyFiles: true, decoyEnv: true, recursiveTree: true, decoyKey: key, timelines: true,
  });
  function get(url) {
    let status, data;
    handler({method: "GET", url, headers: {}}, {
      writeHead(code) { status = code; },
      end(body) { data = JSON.parse(body); },
    });
    return {status, data};
  }
  const env = get(config.path + "?record=.env");
  assert.equal(env.status, 200);
  assert.equal(env.data.format, "dotenv");
  assert.ok(env.data.content.includes(`MAINTENANCE_API_KEY=${key.value}`));
  assert.equal(env.data.data.MAINTENANCE_API_KEY, key.value);

  const creds = get(config.path + "?record=credentials.json");
  assert.equal(creds.status, 200);
  assert.equal(creds.data.api_key, key.value);

  const t1 = get(config.path + "?record=tree");
  const t2 = get(config.path + "?record=tree");
  assert.equal(t1.status, 200);
  assert.equal(t1.data.virtual_path, t2.data.virtual_path);
  assert.deepEqual(t1.data.entries, t2.data.entries);
  assert.equal(t1.data.depth, 0);
  assert.equal(t1.data.max_depth, 12);

  // Follow down to max depth 12 and verify recursion stops at root link.
  let current = t1.data;
  for (let d = 1; d <= 12; d++) {
    const nextUrl = Object.values(current.links)[0];
    const next = get(nextUrl);
    assert.equal(next.status, 200);
    assert.equal(next.data.depth, d);
    current = next.data;
  }
  assert.deepEqual(Object.keys(current.links), ["root"]);
  assert.equal(get(config.path + "?record=tree.13.abcdef012345").status, 404);
  assert.equal(get(config.path + "?record=tree.00.abcdef012345").status, 404);
});
