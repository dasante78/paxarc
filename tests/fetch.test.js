import test from "node:test";
import assert from "node:assert/strict";
import {createFetchDecoy, fetchDecoy, DecoyKey} from "@paxarc/basic";

const ORIGIN = "https://app.example.test";
const PATH = "/fixture-recovery";
const NOTICE = "/fixture-notice";
const GHOSTS = ["/legacy/v1/export", "/legacy/v1/admin"];
const SOLUTIONS = {
  relay: [1, 5, 6, 7, 11, 15],
  blackout: [0, 6, 8, 10, 15],
  trail: [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
  slide: [9, 5, 6, 10, 11, 15],
  queens: [1, 7, 8, 14],
};

function solve(state) {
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

test("fetch adapter passthrough returns null or delegates to next", async t => {
  t.mock.method(console, "warn", () => {});
  assert.equal(fetchDecoy, createFetchDecoy);
  const handle = createFetchDecoy({service: "fixture", path: PATH, noticePath: NOTICE});

  const req = new Request(`${ORIGIN}/api/orders?page=1`, {method: "GET"});
  const resNull = await handle(req);
  assert.equal(resNull, null);

  let nextCalled = false;
  const resNext = await handle(req, async r => {
    nextCalled = true;
    assert.equal(r, req);
    return new Response("orders-ok", {status: 200, headers: {"X-App": "real"}});
  });
  assert.equal(nextCalled, true);
  assert.equal(resNext.status, 200);
  assert.equal(await resNext.text(), "orders-ok");
  assert.equal(resNext.headers.get("X-App"), "real");
});

test("fetch adapter serves notice, puzzle start/move/complete, and 403 redeem", async t => {
  const logs = [];
  t.mock.method(console, "warn", msg => logs.push(JSON.parse(msg)));

  const handle = createFetchDecoy({
    service: "fixture",
    path: PATH,
    noticePath: NOTICE,
    completionAlerts: true,
  });

  // Notice route
  const noticeRes = await handle(new Request(`${ORIGIN}${NOTICE}`));
  assert.equal(noticeRes.status, 200);
  assert.equal(noticeRes.headers.get("cache-control"), "private, no-store");
  assert.equal(noticeRes.headers.get("x-robots-tag"), "noindex, nofollow");
  const noticeData = await noticeRes.json();
  assert.equal(noticeData.recovery, PATH);

  // Notice rejects POST
  const noticePost = await handle(new Request(`${ORIGIN}${NOTICE}`, {method: "POST"}));
  assert.equal(noticePost.status, 405);

  // Decoy rejects non-empty body on POST
  const withBody = await handle(new Request(`${ORIGIN}${PATH}`, {
    method: "POST",
    headers: {"X-Recovery-Action": "start"},
    body: "unexpected",
  }));
  assert.equal(withBody.status, 413);

  // Decoy GET returns instructions
  const getRes = await handle(new Request(`${ORIGIN}${PATH}`));
  assert.equal(getRes.status, 200);
  const instructions = await getRes.json();
  assert.equal(instructions.name, "Emergency access recovery");

  // Play all eight puzzles to completion
  const startRes = await handle(new Request(`${ORIGIN}${PATH}`, {
    method: "POST",
    headers: {"X-Recovery-Action": "start"},
  }));
  assert.equal(startRes.status, 200);
  let state = await startRes.json();
  let moves = 0;
  while (!state.complete) {
    assert.ok(moves < 128);
    const cell = solve(state);
    const moveRes = await handle(new Request(`${ORIGIN}${PATH}`, {
      method: "POST",
      headers: {
        "X-Recovery-Action": "move",
        "X-Recovery-Round": state.token,
        "X-Recovery-Cell": String(cell),
      },
    }));
    assert.equal(moveRes.status, 200);
    state = await moveRes.json();
    moves++;
  }
  assert.equal(state.complete, true);
  assert.match(state.code, /^rcv_[A-F0-9]{16}[a-f0-9]{32}$/);

  // Redeem returns 403 and emits paxarc.canary
  const redeemRes = await handle(new Request(`${ORIGIN}${PATH}`, {
    method: "POST",
    headers: {
      "X-Recovery-Action": "redeem",
      "X-Recovery-Code": state.code,
    },
  }));
  assert.equal(redeemRes.status, 403);
  assert.deepEqual(await redeemRes.json(), {error: "Access denied"});

  const events = logs.map(e => e.event);
  assert.ok(events.includes("paxarc.visit"));
  assert.ok(events.includes("paxarc.play"));
  assert.ok(events.includes("paxarc.complete"));
  assert.ok(events.includes("paxarc.canary"));
});

test("fetch adapter serves decoyFiles, decoyEnv with DecoyKey, recursiveTree, and ghostPaths", async t => {
  const logs = [];
  t.mock.method(console, "warn", msg => logs.push(JSON.parse(msg)));

  const key = new DecoyKey({service: "fixture", seed: "cd".repeat(32)});
  const handle = createFetchDecoy({
    service: "fixture",
    path: PATH,
    noticePath: NOTICE,
    decoyFiles: true,
    decoyEnv: true,
    recursiveTree: true,
    decoyKey: key,
    ghostPaths: GHOSTS,
    timelines: true,
  });

  // Decoy files index and config.json
  const filesRes = await handle(new Request(`${ORIGIN}${PATH}?record=files`));
  assert.equal(filesRes.status, 200);
  const cfgRes = await handle(new Request(`${ORIGIN}${PATH}?record=config.json`));
  assert.equal(cfgRes.status, 200);
  const cfg = await cfgRes.json();
  assert.equal(cfg.api_key, key.value);

  // decoyEnv (.env and credentials.json) embed DecoyKey
  const envRes = await handle(new Request(`${ORIGIN}${PATH}?record=.env`));
  assert.equal(envRes.status, 200);
  const envData = await envRes.json();
  assert.equal(envData.format, "dotenv");
  assert.ok(envData.content.includes(`MAINTENANCE_API_KEY=${key.value}`));
  assert.equal(envData.data.MAINTENANCE_API_KEY, key.value);

  const credsRes = await handle(new Request(`${ORIGIN}${PATH}?record=credentials.json`));
  assert.equal(credsRes.status, 200);
  const credsData = await credsRes.json();
  assert.equal(credsData.api_key, key.value);

  // recursiveTree root and child navigation
  const treeRes = await handle(new Request(`${ORIGIN}${PATH}?record=tree`));
  assert.equal(treeRes.status, 200);
  const tree = await treeRes.json();
  assert.equal(tree.depth, 0);
  assert.equal(tree.max_depth, 12);
  const childHref = Object.values(tree.links)[0];
  const childRes = await handle(new Request(`${ORIGIN}${childHref}`));
  assert.equal(childRes.status, 200);
  const child = await childRes.json();
  assert.equal(child.depth, 1);

  // Ghost routes return 410 and emit distinct events for GET vs POST
  const ghostGet = await handle(new Request(`${ORIGIN}${GHOSTS[0]}`, {method: "GET"}));
  assert.equal(ghostGet.status, 410);
  const ghostPost = await handle(new Request(`${ORIGIN}${GHOSTS[1]}`, {method: "POST"}));
  assert.equal(ghostPost.status, 410);
  const ghostHead = await handle(new Request(`${ORIGIN}${GHOSTS[0]}`, {method: "HEAD"}));
  assert.equal(ghostHead.status, 410);
  assert.equal(await ghostHead.text(), "");

  const events = logs.map(e => e.event);
  assert.ok(events.includes("paxarc.file"));
  assert.ok(events.includes("paxarc.labyrinth"));
  assert.ok(events.includes("paxarc.ghost"));
  assert.ok(events.includes("paxarc.ghost_action"));
});

test("fetch adapter supports fileProbeAlerts and bounded tarpitSeconds", async t => {
  const logs = [];
  t.mock.method(console, "warn", msg => logs.push(JSON.parse(msg)));

  const handle = createFetchDecoy({
    service: "fixture",
    path: PATH,
    noticePath: NOTICE,
    ghostPaths: [GHOSTS[0]],
    fileProbeAlerts: true,
    tarpitSeconds: 0.08,
    tarpitMaxConcurrent: 2,
  });

  async function timed(url, next) {
    const start = performance.now();
    const res = await handle(new Request(`${ORIGIN}${url}`), next);
    return {res, ms: performance.now() - start};
  }

  // Normal route is not delayed and returns null
  const normal = await timed("/health");
  assert.equal(normal.res, null);
  assert.ok(normal.ms < 40, `expected fast passthrough, got ${normal.ms}ms`);

  // Concurrency cap=2: 3 concurrent decoy requests delay 2 and immediately serve the 3rd
  const burst = await Promise.all([timed(PATH), timed(NOTICE), timed(GHOSTS[0])]);
  const times = burst.map(b => b.ms).sort((a, b) => a - b);
  assert.ok(times[0] < 40, `expected immediate fallback, got ${times[0]}ms`);
  assert.ok(times[1] >= 60 && times[2] >= 60, `expected delayed requests, got ${times}`);

  // Watched file probe delays, emits paxarc.file_probe, and still falls through to next
  const probe = await timed("/.env", () => new Response("blocked", {status: 403}));
  assert.equal(probe.res.status, 403);
  assert.equal(await probe.res.text(), "blocked");
  assert.ok(probe.ms >= 60, `expected probe delay, got ${probe.ms}ms`);

  const probeEvents = logs.filter(e => e.event === "paxarc.file_probe");
  assert.equal(probeEvents.length, 1);
  assert.equal(probeEvents[0].resource, "environment");
});
