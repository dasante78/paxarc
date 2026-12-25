import {createServer} from "node:http";
import {DecoyKey, SessionGuard, installDecoy, recoveryNotice} from "@paxarc/basic";

const {recovery: path} = recoveryNotice("/fixture-only");
const decoyKey = process.argv.includes("keys") ?
  new DecoyKey({service: "fixture", seed: "af".repeat(32)}) : undefined;
// Loopback test identities only.
const sessions = new Map(["a", "b"].map(k => [k, {
  workspace: "teamX", account: "privateUser", client: "client" + k.toUpperCase(),
}]));
const guard = process.argv.includes("guard") ? new SessionGuard({
  service: "fixture", identify: req => sessions.get(req.headers["x-fixture"]),
  actions: ["billing", "keys", "roles", "export"],
  mode: process.argv.includes("enforce") ? "enforce" : "observe",
}) : undefined;
const decoy = installDecoy({
  guard,
  decoyKey, completionAlerts: process.argv.includes("complete"),
  decoyFiles: process.argv.includes("files"),
  decoyEnv: process.argv.includes("env"),
  recursiveTree: process.argv.includes("tree"),
  tarpitSeconds: process.argv.includes("tarpit") ? 0.06 : 0,
  tarpitMaxConcurrent: 2,
  contain: process.argv.includes("contain"),
  fileProbeAlerts: process.argv.includes("probes"),
  path, noticePath: "/fixture-metadata", service: "fixture",
  labyrinth: process.argv.includes("labyrinth"),
  timelines: process.argv.includes("timelines"),
  changelog: process.argv.includes("changelog"),
  ghostPaths: process.argv.includes("ghosts") ? ["/fixture-v1/archive", "/fixture-v1/report"] : [],
  honeypots: process.argv.includes("honeypots"),
});
const server = createServer((req, res) => decoy(req, res, () => {
  if (guard && req.url === "/private")
    return guard.protect(req, res, () => res.end("host operation"));
  if (guard && req.method === "POST" && req.url.startsWith("/denied/")) {
    guard.denied(req, req.url.slice(8));
    return res.writeHead(403).end("host");
  }
  if (req.url.split("?", 1)[0] === "/.env")
    return res.writeHead(403, {"X-Host": "fixture"}).end("host denial");
  if (req.url === "/protected") {
    const candidate = req.headers["x-api-key"];
    if (candidate === "fixture-valid") return res.writeHead(200).end("ok");
    decoyKey?.observeRejected(candidate);
    return res.writeHead(401).end("denied");
  }
  if (req.url.split("?", 1)[0] === "/health") res.writeHead(200).end("ok");
  else if (req.url === path + "2") {
    res.statusCode = 202;
    req.pipe(res);
  } else res.writeHead(404).end();
}));
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
