// Local process for an exact-path reverse proxy. No public discovery links.
import {createServer} from "node:http";
import {installDecoy} from "@paxarc/basic";

const port = Number(process.env.PORT || 8040);
const optionalFlag = value => value === undefined ? undefined : value === "1";
const handler = installDecoy({
  service: process.env.PAXARC_SERVICE || "local",
  path: process.env.PAXARC_PATH,
  timelines: process.env.PAXARC_TIMELINES === "1",
  changelog: process.env.PAXARC_CHANGELOG === "1",
  ghostPaths: process.env.PAXARC_GHOST_PATHS?.split(",").map(value => value.trim()) ?? [],
  labyrinth: process.env.PAXARC_LABYRINTH === "1",
  honeypots: optionalFlag(process.env.PAXARC_HONEYPOTS),
  honeytokens: optionalFlag(process.env.PAXARC_HONEYTOKENS),
  noticePath: process.env.PAXARC_NOTICE_PATH,
  webhook: process.env.PAXARC_WEBHOOK || undefined,
});
const server = createServer({headersTimeout: 5000, requestTimeout: 10000}, handler);
server.listen(port, "127.0.0.1", () => {
  console.log("Decoy ready on loopback port " + server.address().port);
});
