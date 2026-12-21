import {createServer} from "node:http";
import {installDecoy, recoveryNotice} from "@paxarc/basic";

const {recovery: path} = recoveryNotice("/fixture-only");
const decoy = installDecoy({
  path, noticePath: "/fixture-metadata", service: "fixture",
  labyrinth: process.argv.includes("labyrinth"),
  timelines: process.argv.includes("timelines"),
  changelog: process.argv.includes("changelog"),
  ghostPaths: process.argv.includes("ghosts") ? ["/fixture-v1/archive", "/fixture-v1/report"] : [],
  honeypots: process.argv.includes("honeypots"),
});
const server = createServer((req, res) => decoy(req, res, () => {
  if (req.url.split("?", 1)[0] === "/health") res.writeHead(200).end("ok");
  else if (req.url === path + "2") {
    res.statusCode = 202;
    req.pipe(res);
  } else res.writeHead(404).end();
}));
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
