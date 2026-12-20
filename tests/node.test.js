import test from "node:test";
import assert from "node:assert/strict";
import {protect} from "@paxarc/basic";
import {createKeyChallenge} from "../paxarc/ui/arcade.js";

test("the key needs eight different wins, retains the first part and follows catalog order", () => {
  const games = ["relay", "blackout", "trail", "slide", "queens", "count", "ten", "signal"];
  const collect = createKeyChallenge(games);
  const win = i => collect({game: games[i], won: true, keyPart: "A" + i});
  assert.equal(collect({game: "slide", won: false}).count, 0);
  assert.equal(win(7).next, "relay");
  assert.equal(win(1).next, "trail");
  assert.equal(win(0).next, "trail");
  const replay = collect({game: "relay", won: true, keyPart: "FF"});
  assert.equal(replay.added, false);
  assert.equal(replay.count, 3);
  assert.equal(replay.slots[0], "A0");
  for (const i of [6, 2, 3, 5]) assert.equal(win(i).key, null);
  const complete = win(4);
  assert.equal(complete.key, "DEMO-A0A1A2A3A4A5A6A7");
  assert.equal(complete.next, undefined);
  assert.equal(win(4).key, complete.key);
  assert.equal(createKeyChallenge(games)({game: "relay", won: false}).count, 0);
});

function post(handler, route, headers) {
  let status;
  let data;
  handler({method: "POST", url: "/_arcade/" + route, headers}, {
    writeHead(code) { status = code; },
    end(body) { data = JSON.parse(body); },
  });
  return {status, data};
}

test("validates operator configuration", () => {
  for (const path of ["/", "/../api", "//host", "api", "/a?b"])
    assert.throws(() => protect({path}));
  for (const webhook of ["http://example.test", "https://a:b@example.test", "file:///x"])
    assert.throws(() => protect({webhook}));
  assert.throws(() => protect({repo: "line\nbreak"}));
});

test("expires old games and bounds live sessions", t => {
  let now = 0, token;
  t.mock.method(performance, "now", () => now);
  const handler = protect();
  for (let i = 0; i < 257; i++) {
    now = i * 1000;
    const result = post(handler, "start", {"x-arcade-game": "relay"});
    if (!i) token = result.data.token;
    assert.equal(result.status, i < 256 ? 200 : 429);
  }
  now = 600000;
  assert.equal(post(handler, "move", {"x-arcade-token": token, "x-arcade-cell": "1"}).status, 409);
  assert.equal(post(handler, "start", {"x-arcade-game": "relay"}).status, 200);
});

test("never forwards request data and bounds webhook fanout", async t => {
  const log = t.mock.method(console, "warn", () => {});
  const calls = t.mock.method(globalThis, "fetch", async () => { throw new Error("private"); });
  const handler = protect({repo: "test", webhook: "https://example.test/private"});
  for (let i = 0; i < 3; i++) {
    const {data} = post(handler, "start", {"x-arcade-game": "relay"});
    const result = post(handler, "move", {"x-arcade-token": data.token, "x-arcade-cell": "1", cookie: "user"});
    assert.equal(result.status, 200);
  }
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.mock.callCount(), 2);
  const request = calls.mock.calls[0].arguments[1];
  assert.equal(request.redirect, "error");
  assert.deepEqual(Object.keys(JSON.parse(request.body)).sort(), ["at","event","game","repo"]);
  const messages = log.mock.calls.map(c => c.arguments[0]).join(" ");
  assert.match(messages, /busy/);
  assert.match(messages, /delivery failed/);
  assert.doesNotMatch(messages, /private|user/);
});
