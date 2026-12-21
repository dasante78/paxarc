import {createServer} from "node:http";
import {DecoyKey, installDecoy, recoveryNotice} from "@paxarc/basic";

const {recovery: path} = recoveryNotice("/fixture-only");
const decoyKey = process.argv.includes("keys") ?
  new DecoyKey({service: "fixture", seed: "af".repeat(32)}) : undefined;
const decoy = installDecoy({
  decoyKey, completionAlerts: process.argv.includes("complete"),
  decoyFiles: process.argv.includes("files"),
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
