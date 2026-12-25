import assert from "node:assert/strict";
import {createServer} from "node:http";
import test from "node:test";
import {DecoyKey, Extensions, createFetchDecoy, installDecoy} from "../sdk/js/index.js";
import {MAX_DUNGEON_SESSIONS} from "../sdk/js/dungeon.js";

const FLOOR_1_PATH = ["south", "south", "south", "south", "east", "east", "east"];
const FLOOR_2_PATH = ["south", "south", "east", "south", "south", "west"];
const FLOOR_3_PATH = ["south", "south", "south", "south", "east", "east", "east"];
const SOLUTIONS = {
  relay: [1, 5, 6, 7, 11, 15],
  blackout: [0, 6, 8, 10, 15],
  trail: [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
  slide: [9, 5, 6, 10, 11, 15],
  queens: [1, 7, 8, 14],
};

function solveMove(state) {
  const {game, board} = state;
  if (game === "signal") return board.findIndex(v => board.filter(x => x === v).length === 1);
  if (game === "count") return board.indexOf(String(state.moves + 1));
  if (game === "ten") {
    const j = state.picked;
    if (j === null) return state.legal[0];
    return state.legal.find(i => i !== j && Number(board[i]) + Number(board[j]) === 10);
  }
  return SOLUTIONS[game][state.moves];
}

async function listen(handler) {
  const server = createServer(handler);
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const {port} = server.address();
  return {server, base: `http://127.0.0.1:${port}`};
}

test("default-off behavior and option validation for prizeDecoyKey and dungeon", async t => {
  t.mock.method(console, "warn", () => {});
  assert.throws(() => installDecoy({service: "svc", path: "/d", prizeDecoyKey: true}), /prizeDecoyKey requires decoyKey/);
  assert.throws(() => installDecoy({service: "svc", path: "/d", prizeDecoyKey: "yes"}), TypeError);
  assert.throws(() => installDecoy({service: "svc", path: "/d", dungeonEndless: true}), /dungeonEndless requires dungeon: true/);
  assert.throws(() => installDecoy({service: "svc", path: "/d", dungeon: 1}), TypeError);

  const {server, base} = await listen(installDecoy({service: "svc", path: "/decoy", decoyFiles: true}));
  try {
    const root = await (await fetch(`${base}/decoy`)).json();
    assert.equal(root.links.dungeon, undefined);
    const files = await (await fetch(`${base}/decoy?record=files`)).json();
    assert.equal(files.links.dungeon, undefined);
    const res = await fetch(`${base}/decoy?record=dungeon`);
    assert.equal(res.status, 404);
  } finally {
    server.close();
  }
});

test("prizeDecoyKey returns deterministic key on puzzle completion and emits engagement metrics", async t => {
  t.mock.method(console, "warn", () => {});
  const events = [];
  const ext = new Extensions({service: "orders-api"}).destination("mem", e => events.push(e));
  const marker = new DecoyKey({service: "orders-api", seed: "ab".repeat(32), extensions: ext});
  const handle = createFetchDecoy({
    service: "orders-api",
    path: "/maint",
    completionAlerts: true,
    decoyKey: marker,
    prizeDecoyKey: true,
    extensions: ext,
  });

  let res = await handle(new Request("http://local/maint", {method: "POST", headers: {"X-Recovery-Action": "start"}}));
  let data = await res.json();
  let totalMoves = 0;
  while (!data.complete) {
    const cell = solveMove(data);
    res = await handle(new Request("http://local/maint", {
      method: "POST",
      headers: {
        "X-Recovery-Action": "move",
        "X-Recovery-Round": data.token,
        "X-Recovery-Cell": String(cell),
      },
    }));
    assert.equal(res.status, 200);
    data = await res.json();
    totalMoves++;
  }
  assert.equal(data.complete, true);
  assert.equal(data.maintenance_api_key, marker.value);
  assert.match(data.maintenance_api_key_hint, /X-API-Key/);

  const redeem = await handle(new Request("http://local/maint", {
    method: "POST",
    headers: {"X-Recovery-Action": "redeem", "X-Recovery-Code": data.code},
  }));
  assert.equal(redeem.status, 403);

  marker.observeRejected(data.maintenance_api_key);
  assert.equal(await ext.flush(2), true);

  const completeEvt = events.find(e => e.type === "paxarc.complete");
  const canaryEvt = events.find(e => e.type === "paxarc.canary");
  const keyEvt = events.find(e => e.type === "paxarc.decoy_key");
  assert.equal(completeEvt.evidence.moves_count, totalMoves);
  assert.ok(completeEvt.evidence.elapsed_seconds >= 0);
  assert.equal(canaryEvt.evidence.moves_count, totalMoves);
  assert.ok(canaryEvt.evidence.elapsed_seconds >= 0);
  assert.equal(keyEvt.evidence.resource, "maintenance");
  assert.ok(!JSON.stringify(events).includes(marker.value));
});

test("dungeon navigation, prize key, throttled alerts, and bounded eviction over HTTP and Fetch", async t => {
  t.mock.method(console, "warn", () => {});
  const events = [];
  const ext = new Extensions({service: "vault-api"}).destination("mem", e => events.push(e));
  const marker = new DecoyKey({service: "vault-api", seed: "cd".repeat(32), extensions: ext});

  const {server, base} = await listen(installDecoy({
    service: "vault-api",
    path: "/maint",
    decoyFiles: true,
    decoyKey: marker,
    prizeDecoyKey: true,
    dungeon: true,
    extensions: ext,
  }));

  try {
    const root = await (await fetch(`${base}/maint`)).json();
    assert.equal(root.links.dungeon, "/maint?record=dungeon");
    const files = await (await fetch(`${base}/maint?record=files`)).json();
    assert.equal(files.links.dungeon, "/maint?record=dungeon");

    const headRes = await fetch(`${base}/maint?record=dungeon`, {method: "HEAD"});
    assert.equal(headRes.status, 200);

    const startRes = await fetch(`${base}/maint?record=dungeon`);
    const startText = await startRes.text();
    assert.equal(startRes.status, 200);
    assert.ok(Buffer.byteLength(startText, "utf8") < 2048);
    const startView = JSON.parse(startText);
    const sessionId = startView.session;
    assert.equal(startView.floor, 1);
    assert.ok(startView.map.includes("@"));

    // Blocked move -> 422
    const blocked = await fetch(`${base}/maint?record=dungeon`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session: sessionId, action: "north"}),
    });
    assert.equal(blocked.status, 422);

    // Oversized body -> 413
    const big = await fetch(`${base}/maint?record=dungeon`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: "x".repeat(600),
    });
    assert.equal(big.status, 413);

    let last;
    for (const action of [...FLOOR_1_PATH, ...FLOOR_2_PATH, ...FLOOR_3_PATH]) {
      const r = await fetch(`${base}/maint?record=dungeon`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({session: sessionId, action}),
      });
      assert.equal(r.status, 200);
      last = await r.json();
    }
    const expectedMoves = FLOOR_1_PATH.length + FLOOR_2_PATH.length + FLOOR_3_PATH.length;
    assert.equal(last.complete, true);
    assert.equal(last.moves_count, expectedMoves);
    assert.equal(last.maintenance_api_key, marker.value);
    assert.ok(last.code.startsWith("rcv_"));

    const redeem = await fetch(`${base}/maint`, {
      method: "POST",
      headers: {"X-Recovery-Action": "redeem", "X-Recovery-Code": last.code},
    });
    assert.equal(redeem.status, 403);

    assert.equal(await ext.flush(2), true);
    const dungeonEvents = events.filter(e => e.type === "paxarc.labyrinth" && e.evidence.resource === "dungeon");
    assert.deepEqual(dungeonEvents.map(e => e.evidence.moves_count), [0, 7, 10, 13, 20]);
    assert.ok(!JSON.stringify(events).includes(marker.value));

    // Bounded session eviction (> 256)
    const first = (await (await fetch(`${base}/maint?record=dungeon`)).json()).session;
    for (let i = 0; i < MAX_DUNGEON_SESSIONS; i++) {
      const r = await fetch(`${base}/maint?record=dungeon`);
      assert.equal(r.status, 200);
    }
    const evicted = await fetch(`${base}/maint?record=dungeon`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session: first, action: "search"}),
    });
    assert.equal(evicted.status, 409);
  } finally {
    server.close();
  }
});

test("dungeonEndless has no exit on floor 3 via Fetch adapter", async t => {
  t.mock.method(console, "warn", () => {});
  const handle = createFetchDecoy({
    service: "trap-api",
    path: "/maint",
    dungeon: true,
    dungeonEndless: true,
  });

  const startView = await (await handle(new Request("http://local/maint?record=dungeon"))).json();
  const sessionId = startView.session;
  let last;
  for (const action of [...FLOOR_1_PATH, ...FLOOR_2_PATH]) {
    const r = await handle(new Request("http://local/maint?record=dungeon", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session: sessionId, action}),
    }));
    assert.equal(r.status, 200);
    last = await r.json();
  }
  assert.equal(last.floor, 3);
  assert.ok(!last.map.includes("V"));

  for (const action of FLOOR_3_PATH) {
    const r = await handle(new Request("http://local/maint?record=dungeon", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session: sessionId, action}),
    }));
    last = await r.json();
    assert.equal(last.complete, undefined);
  }

  const clues = new Set();
  for (let i = 0; i < 6; i++) {
    const r = await handle(new Request("http://local/maint?record=dungeon", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session: sessionId, action: "search"}),
    }));
    last = await r.json();
    assert.equal(last.complete, undefined);
    clues.add(last.description);
  }
  assert.ok(clues.size >= 2);
});
