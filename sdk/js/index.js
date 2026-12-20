import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {start, legal, play} from "./games.js";

const read = file => readFileSync(new URL("../../paxarc/ui/" + file, import.meta.url));
const assets = new Map([
  ["/", ["text/html", read("index.html")]],
  ["/arcade.js", ["text/javascript", read("arcade.js")]],
  ["/arcade.css", ["text/css", read("arcade.css")]],
  ["/games", ["application/json", read("games.json")]],
]);
const games = JSON.parse(assets.get("/games")[1]);
const headers = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
  "X-Robots-Tag": "noindex, nofollow",
  "X-Content-Type-Options": "nosniff",
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
};

function alerts(repo, webhook) {
  if (typeof repo !== "string" || !/^[a-zA-Z0-9_.-]{1,80}(\/[a-zA-Z0-9_.-]{1,100})?$/.test(repo))
    throw new Error("Use a short project name or owner/repo");
  const target = webhook == null ? null : new URL(webhook);
  if (target && (target.protocol !== "https:" || target.username || target.password || target.hash || target.port === "0"))
    throw new Error("Use an HTTPS webhook without credentials or fragment");
  let pending = 0;
  return game => {
    const body = JSON.stringify({event: "paxarc.play", repo, game, at: new Date().toISOString()});
    console.warn(body);
    if (!target) return;
    if (pending >= 2) return console.warn("Paxarc webhook busy, delivery skipped");
    pending++;
    fetch(target, {method: "POST", body, headers: {"Content-Type": "application/json"},
      redirect: "error", signal: AbortSignal.timeout(3000)})
      .then(res => {
        if (!res.ok) console.warn("Paxarc webhook rejected alert");
        return res.body?.cancel();
      })
      .catch(() => console.warn("Paxarc webhook delivery failed"))
      .finally(() => { pending--; });
  };
}

/** Node HTTP handler or Express middleware. Reserve this prefix before fallback routes. */
export function protect({repo = "local", path = "/_arcade", webhook} = {}) {
  if (typeof path !== "string" || !/^(\/[A-Za-z0-9_-]+)+$/.test(path) || path.length > 128)
    throw new Error("Use a dedicated path such as /_arcade");
  const alert = alerts(repo, webhook);
  const sessions = new Map();
  const starts = [];

  return (req, res, next) => {
    const url = req.url.split("?", 1)[0];
    if (url !== path && !url.startsWith(path + "/")) {
      if (next) return next();
      res.writeHead(404);
      return res.end();
    }
    if (url === path) {
      res.writeHead(308, {...headers, Location: path + "/"});
      return res.end();
    }
    const route = url.slice(path.length);
    const send = (code, body, mime = "application/json") => {
      res.writeHead(code, {...headers, "Content-Type": mime + "; charset=utf-8"});
      res.end(body);
    };
    const error = (code, message) => send(code, JSON.stringify({error: message}));
    if (assets.has(route)) {
      if (!["GET", "HEAD"].includes(req.method)) return error(405, "Use GET");
      const [mime, body] = assets.get(route);
      return send(200, body, mime);
    }
    if (route !== "/start" && route !== "/move") return error(404, "Not found");
    if (req.method !== "POST") return error(405, "Use POST");
    const h = req.headers;
    if (!["none", "same-origin"].includes(h["sec-fetch-site"] ?? "none"))
      return error(403, "Cross-site play disabled");
    if ("transfer-encoding" in h || (h["content-length"] ?? "0") !== "0")
      return error(413, "No request body expected");
    const now = performance.now();
    function save(state, deadline) {
      const allowed = state.won || state.moves >= 128 ? [] :
        state.board.map((_, i) => i).filter(i => legal(state, i));
      const token = allowed.length ? randomBytes(16).toString("hex") : null;
      if (token) sessions.set(token, {state, deadline});
      send(200, JSON.stringify({...state, legal: allowed, token}));
    }
    if (route === "/start") {
      const game = h["x-arcade-game"];
      if (!Object.hasOwn(games, game)) return error(400, "Unknown game");
      while (starts.length && now - starts[0] >= 60000) starts.shift();
      if (starts.length >= 60) return error(429, "Try again in a minute");
      starts.push(now);
      for (const [key, item] of sessions) if (item.deadline <= now) sessions.delete(key);
      if (sessions.size >= 256) return error(429, "Arcade full");
      return save(start(game, games), now + 600000);
    }
    const token = h["x-arcade-token"];
    const cell = h["x-arcade-cell"];
    if (!/^[a-f0-9]{32}$/.test(token) || !/^([0-9]|1[0-5])$/.test(cell))
      return error(400, "Invalid move");
    const session = sessions.get(token);
    if (!session || session.deadline <= now) {
      sessions.delete(token);
      return error(409, "Start a new round");
    }
    const {state, deadline} = session;
    if (!legal(state, +cell)) return error(422, "Choose a legal tile");
    sessions.delete(token);
    play(state, +cell);
    if (state.moves === 1) alert(state.game);
    save(state, deadline);
  };
}
