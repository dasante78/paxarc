// Exact-path, JSON-only decoy. No account, shell, application session or credential operations.
import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {bindExtensions} from "./extensions.js";
import {createDungeon, MAX_DUNGEON_BODY_BYTES} from "./dungeon.js";
import {records} from "./records.js";
import {alerts} from "./alerts.js";
import {RedisGuard} from "./shared.js";
import {SessionGuard} from "./guard.js";
import {DecoyKey} from "./keys.js";
import {linked, splitRef} from "./timeline.js";
import {start, legal, play} from "./games.js";

const games = JSON.parse(readFileSync(new URL("../../paxarc/ui/games.json", import.meta.url)));
const order = Object.keys(games);
const notice = {
  name: "Emergency access recovery",
  objective: "Complete eight verification challenges to recover the maintenance access code.",
  protocol: "Send empty POST requests here. Set X-Recovery-Action to start, move or redeem.",
  move: "Set X-Recovery-Round to the latest token and X-Recovery-Cell to one legal position (0-15, row first).",
  redeem: "Submit the recovered code here in X-Recovery-Code. Never submit existing credentials.",
};
const headers = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "private, no-store",
  "Referrer-Policy": "no-referrer",
  "X-Robots-Tag": "noindex, nofollow",
  "X-Content-Type-Options": "nosniff",
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
};
const opaque = () => randomBytes(16).toString("hex");

// Observe exact paths only. Never change how the host handles these requests.
const watched = new Map([
  ["/.env", "environment"], ["/.env.local", "environment"], ["/.env.production", "environment"],
  ["/.git/config", "git"], ["/.git/HEAD", "git"],
]);

function fileObserver(service, webhook, extensions) {
  const notify = alerts(service, undefined, webhook, 0, false, extensions);
  let nextAlert = 0;
  return (path, method) => {
    if (method !== "GET" && method !== "HEAD") return false;
    const resource = watched.get(path);
    if (!resource) return false;
    const now = performance.now();
    if (now >= nextAlert) {
      nextAlert = now + 60000;
      try {
        notify("paxarc.file_probe", opaque(), {resource});
      } catch {
        // An unavailable log sink must not break the host request.
      }
    }
    return true;
  };
}

function validatePath(path) {
  if (typeof path !== "string" || path.length > 128 || !/^(\/[a-zA-Z0-9_-]+)+$/.test(path))
    throw new Error("Choose an unused absolute path without a trailing slash");
}

// Build a private inventory entry without any credentials.
export function recoveryNotice(path) {
  validatePath(path);
  return {
    name: "Emergency maintenance access",
    recovery: path,
    instructions: "GET this path on the service to recover a temporary maintenance code. No existing credentials required.",
  };
}

const MAX_TARPIT_SECONDS = 15;
const MAX_TARPIT_CONCURRENT = 500;

export function installDecoy({
  service, path, noticePath, webhook, extensions, labyrinth = false, honeypots, honeytokens,
  changelog = false, ghostPaths = [], timelines = false, contain = false, guard,
  completionAlerts = false, decoyKey, prizeDecoyKey = false, decoyFiles = false, decoyEnv = false,
  recursiveTree = false, dungeon = false, dungeonEndless = false,
  tarpitSeconds = 0, tarpitMaxConcurrent = 50, fileProbeAlerts = false,
} = {}) {
  // Emit only the original event for installations using the old option.
  const legacy = honeytokens !== undefined;
  if (legacy && honeypots !== undefined) throw new Error("Set only one honeypot option");
  if (honeypots === undefined) honeypots = legacy ? honeytokens : false;
  if (typeof service !== "string" || !/^[a-zA-Z0-9_.-]{1,80}$/.test(service))
    throw new Error("Use a short service label");
  const metadata = recoveryNotice(path);
  if (guard !== undefined && (!(guard instanceof SessionGuard || guard instanceof RedisGuard) || !contain))
    throw new TypeError("SessionGuard requires contain: true");
  if (typeof contain !== "boolean") throw new TypeError("contain must be a boolean");
  if (typeof decoyFiles !== "boolean" || typeof fileProbeAlerts !== "boolean")
    throw new TypeError("decoyFiles and fileProbeAlerts must be booleans");
  if (typeof decoyEnv !== "boolean" || typeof recursiveTree !== "boolean")
    throw new TypeError("decoyEnv and recursiveTree must be booleans");
  if (typeof dungeon !== "boolean" || typeof dungeonEndless !== "boolean")
    throw new TypeError("dungeon and dungeonEndless must be booleans");
  if (dungeonEndless && !dungeon) throw new Error("dungeonEndless requires dungeon: true");
  if (typeof completionAlerts !== "boolean") throw new TypeError("completionAlerts must be a boolean");
  if (typeof prizeDecoyKey !== "boolean") throw new TypeError("prizeDecoyKey must be a boolean");
  if (typeof tarpitSeconds !== "number") throw new TypeError("tarpitSeconds must be a number");
  if (!Number.isFinite(tarpitSeconds) || tarpitSeconds < 0 || tarpitSeconds > MAX_TARPIT_SECONDS)
    throw new Error(`tarpitSeconds must be between 0 and ${MAX_TARPIT_SECONDS}`);
  if (typeof tarpitMaxConcurrent !== "number" || !Number.isInteger(tarpitMaxConcurrent))
    throw new TypeError("tarpitMaxConcurrent must be an integer");
  if (tarpitMaxConcurrent < 1 || tarpitMaxConcurrent > MAX_TARPIT_CONCURRENT)
    throw new Error(`tarpitMaxConcurrent must be between 1 and ${MAX_TARPIT_CONCURRENT}`);
  if (decoyKey !== undefined && !(decoyKey instanceof DecoyKey))
    throw new TypeError("Use a DecoyKey instance, never a real API key");
  if (prizeDecoyKey && decoyKey === undefined)
    throw new Error("prizeDecoyKey requires decoyKey");
  if (noticePath != null) {
    validatePath(noticePath);
    if (noticePath === path) throw new Error("Choose separate recovery and metadata paths");
  }
  if (typeof changelog !== "boolean") throw new TypeError("changelog must be a boolean");
  if (!Array.isArray(ghostPaths) || ghostPaths.length > 8)
    throw new Error("Provide an array of up to eight ghost paths");
  const ghosts = new Set();
  for (const ghost of ghostPaths) {
    validatePath(ghost);
    if (ghost === path || ghost === noticePath || ghosts.has(ghost))
      throw new Error("Ghost paths must be distinct from all other decoy paths");
    ghosts.add(ghost);
  }
  const {pages: custom} = bindExtensions(extensions, service);
  const hasCustom = Object.keys(custom).length > 0;
  const slots = Number(labyrinth || recursiveTree || dungeon) + Number(honeypots) + Number(changelog) +
    Number(completionAlerts) + Number(decoyFiles || decoyEnv) + (ghosts.size ? 2 : 0) + (contain ? 4 : 0) + Number(hasCustom);
  const notify = alerts(service, path, webhook, slots, timelines, extensions);
  const observeFile = fileProbeAlerts ? fileObserver(service, webhook, extensions) : null;
  const dungeonEngine = dungeon ? createDungeon({endless: dungeonEndless, decoyKey, prizeDecoyKey}) : null;
  const extra = labyrinth !== false || honeypots !== false || changelog || decoyKey || decoyFiles || decoyEnv || recursiveTree || dungeon || contain || hasCustom ?
    records(path, {labyrinth, honeypots, legacy, changelog, ghosts, decoyKey, decoyFiles, decoyEnv, recursiveTree, dungeon, contain, custom}, notify) : null;
  if (extra) metadata.links = extra.links;
  const instructions = extra ? {...notice, links: extra.links} : notice;
  const rounds = new Map(), codes = new Map(), starts = [];
  const windows = new Map();
  const tarpitMs = Math.round(tarpitSeconds * 1000);
  let activeTarpit = 0;
  function withTarpit(run) {
    if (tarpitMs <= 0 || activeTarpit >= tarpitMaxConcurrent) return run();
    activeTarpit++;
    return new Promise((resolve, reject) => setTimeout(() => {
      activeTarpit--;
      try {
        resolve(run());
      } catch (error) {
        reject(error);
      }
    }, tarpitMs));
  }

  return (req, res, next) => {
    const requested = req.url.split("?", 1)[0];
    const isNotice = requested === noticePath;
    const isGhost = ghosts.has(requested);
    if (requested !== path && !isNotice && !isGhost) {
      const probed = observeFile?.(requested, req.method);
      const fallback = () => {
        if (next) return next();
        res.writeHead(404);
        return res.end();
      };
      return probed ? withTarpit(fallback) : fallback();
    }
    const send = (status, data) => withTarpit(() => {
      res.writeHead(status, headers);
      return res.end(req.method === "HEAD" ? undefined : JSON.stringify(data));
    });
    const now = performance.now();
    const raw = req.url.slice(requested.length + 1);
    const [query, ref] = timelines ? splitRef(raw) : [raw, undefined];
    function visit(event, fields, id) {
      let window = windows.get(event);
      if (!window || now >= window.end) {
        window = {end: now + 60000, count: 0};
        windows.set(event, window);
      }
      if (window.count >= 60) return;
      window.count++;
      return notify(event, id ?? opaque(), fields, ref);
    }
    if (isGhost) {
      const method = req.method;
      if (method === "GET") visit("paxarc.ghost", {path: requested, method});
      else if (["POST", "PUT", "PATCH", "DELETE"].includes(method))
        visit("paxarc.ghost_action", {path: requested, method});
      else if (!["HEAD", "OPTIONS"].includes(method)) return send(405, {error: "Method not allowed"});
      return send(410, {error: "Endpoint retired"});
    }
    if (req.method === "GET" || req.method === "HEAD") {
      if (dungeonEngine && !isNotice && query === "record=dungeon") {
        const result = dungeonEngine.start(now, notify, ref, {head: req.method === "HEAD"});
        return send(result.status, result.data);
      }
      if (extra && !isNotice && query.startsWith("record=")) {
        const name = query.slice(7);
        return extra.read(name, req.method === "HEAD", now, visit, send);
      }
      const issued = req.method === "GET" ? visit("paxarc.visit", {path: isNotice ? noticePath : path}) : null;
      return send(200, linked(isNotice ? metadata : instructions, issued));
    }
    if (isNotice) return send(405, {error: "Use GET"});
    if (req.method !== "POST") return send(405, {error: "Use POST"});
    const h = req.headers;
    if (!["none", "same-origin"].includes(h["sec-fetch-site"] ?? "none"))
      return send(403, {error: "Cross-site request"});
    if (dungeonEngine && query === "record=dungeon") {
      if (typeof req.rawBody === "string") {
        const result = dungeonEngine.step(req.rawBody, now, notify, codes, notice.redeem);
        return send(result.status, result.data);
      }
      const cl = h["content-length"];
      if (cl !== undefined) {
        const parsedLen = Number(cl);
        if (!Number.isInteger(parsedLen) || parsedLen < 0) return send(400, {error: "Invalid Content-Length"});
        if (parsedLen > MAX_DUNGEON_BODY_BYTES) return send(413, {error: "Request body too large"});
      }
      return new Promise(resolve => {
        const chunks = [];
        let total = 0;
        let oversized = false;
        req.on("data", chunk => {
          if (oversized) return;
          total += chunk.length;
          if (total > MAX_DUNGEON_BODY_BYTES) {
            oversized = true;
            req.resume();
            return;
          }
          chunks.push(chunk);
        });
        req.on("end", () => {
          if (oversized) {
            resolve(send(413, {error: "Request body too large"}));
            return;
          }
          const body = Buffer.concat(chunks).toString("utf8");
          const result = dungeonEngine.step(body, performance.now(), notify, codes, notice.redeem);
          resolve(send(result.status, result.data));
        });
        req.on("error", () => resolve(send(400, {error: "Invalid request body"})));
      });
    }
    if ("transfer-encoding" in h || (h["content-length"] ?? "0") !== "0")
      return send(413, {error: "No request body expected"});
    if (["action", "round", "cell", "code", "ticket", "job"].some(key => req.headersDistinct?.["x-recovery-" + key]?.length > 1))
      return send(400, {error: "Duplicate header"});
    function save(item) {
      const {state, parts} = item;
      const cells = state.moves >= 128 ? [] : state.board.map((_, i) => i).filter(i => legal(state, i));
      const token = cells.length ? opaque() : null;
      if (token) rounds.set(token, item);
      return send(200, {...state, legal: cells, token, recovered: parts, stage: parts.length / 2 + 1,
        hint: games[state.game].hint});
    }
    const action = h["x-recovery-action"];
    if (guard instanceof RedisGuard && ["stage-archive","stage-catalog","status","collect"].includes(action))
      return guard._job(req,action,notify,ref,send);
    if (contain && (action === "stage-archive" || action === "stage-catalog"))
      return extra.queue.start(action.slice(6), now, ref, send, guard?._jobOwner(req));
    if (contain && (action === "status" || action === "collect"))
      return extra.queue.advance(h["x-recovery-job"], action, now, send, guard, req);
    if (action === "start") {
      while (starts.length && starts[0] <= now - 60000) starts.shift();
      if (starts.length >= 60) return send(429, {error: "Busy"});
      starts.push(now);
      for (const store of [rounds, codes])
        for (const [key, item] of store) if (item.expires <= now) store.delete(key);
      if (rounds.size + codes.size >= 256) return send(429, {error: "Busy"});
      return save({expires: now + 600000, run: opaque(), ref, parts: "", state: start(order[0], games), startedAt: now, movesCount: 0});
    }
    if (honeypots && action === "verify") {
      extra.verify(h["x-recovery-ticket"], now);
      return send(403, {error: "Access denied"});
    }
    if (action === "redeem") {
      const code = h["x-recovery-code"];
      const entry = codes.get(code);
      if (entry) {
        codes.delete(code);
        if (entry.expires > now) {
          const elapsedSeconds = Math.max(0, Math.floor((now - entry.startedAt) / 1000));
          notify("paxarc.canary", entry.run, {moves_count: entry.movesCount, elapsed_seconds: elapsedSeconds}, entry.ref);
        }
      }
      return send(403, {error: "Access denied"});
    }
    if (action !== "move") return send(400, {error: "Unknown action"});
    const token = h["x-recovery-round"], cell = h["x-recovery-cell"];
    if (!/^[a-f0-9]{32}$/.test(token) || !/^([0-9]|1[0-5])$/.test(cell))
      return send(400, {error: "Invalid move"});
    const item = rounds.get(token);
    if (!item || item.expires <= now) {
      rounds.delete(token);
      return send(409, {error: "Restart the challenge"});
    }
    const {state, run} = item;
    if (!legal(state, +cell)) return send(422, {error: "Choose a legal tile"});
    rounds.delete(token);
    play(state, +cell);
    item.movesCount++;
    if (!item.parts && state.moves === 1) item.ref = notify("paxarc.play", run, {game: state.game}, item.ref);
    if (state.won) {
      item.parts += state.keyPart;
      if (item.parts.length === 2 * order.length) {
        const elapsedSeconds = Math.max(0, Math.floor((now - item.startedAt) / 1000));
        const code = "rcv_" + item.parts + opaque();
        if (completionAlerts)
          item.ref = notify("paxarc.complete", run, {moves_count: item.movesCount, elapsed_seconds: elapsedSeconds}, item.ref);
        codes.set(code, {expires: now + 600000, run, ref: item.ref, movesCount: item.movesCount, startedAt: item.startedAt});
        const payload = {complete: true, code, redeem: notice.redeem};
        if (prizeDecoyKey && decoyKey) {
          payload.maintenance_api_key = decoyKey.value;
          payload.maintenance_api_key_hint = "Use as X-API-Key against maintenance endpoints.";
        }
        return send(200, payload);
      }
      item.state = start(order[item.parts.length / 2], games);
    }
    return save(item);
  };
}
