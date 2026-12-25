// Local process for an exact-path reverse proxy. No public discovery links.
import {createServer} from "node:http";
import {DecoyKey, installDecoy} from "@paxarc/basic";

const port = Number(process.env.PORT || 8040);
const host = process.env.HOST || "127.0.0.1";
const optionalFlag = value => value === undefined ? undefined : value === "1";
const service = process.env.PAXARC_SERVICE || "local";
const seed = process.env.PAXARC_DECOY_SEED;
const tarpitSeconds = process.env.PAXARC_TARPIT_SECONDS === undefined ? 0 : Number(process.env.PAXARC_TARPIT_SECONDS);
const tarpitMaxConcurrent = process.env.PAXARC_TARPIT_MAX_CONCURRENT === undefined ? 50 : Number(process.env.PAXARC_TARPIT_MAX_CONCURRENT);
const handler = installDecoy({
  service,
  contain: process.env.PAXARC_CONTAIN === "1",
  completionAlerts: process.env.PAXARC_COMPLETION_ALERTS === "1",
  decoyFiles: process.env.PAXARC_DECOY_FILES === "1",
  decoyEnv: process.env.PAXARC_DECOY_ENV === "1",
  recursiveTree: process.env.PAXARC_RECURSIVE_TREE === "1",
  dungeon: process.env.PAXARC_DUNGEON === "1",
  dungeonEndless: process.env.PAXARC_DUNGEON_ENDLESS === "1",
  tarpitSeconds,
  tarpitMaxConcurrent,
  fileProbeAlerts: process.env.PAXARC_FILE_PROBE_ALERTS === "1",
  // The real service must observe rejected keys using this same seed and service.
  decoyKey: seed === undefined ? undefined : new DecoyKey({service, seed}),
  prizeDecoyKey: process.env.PAXARC_PRIZE_DECOY_KEY === "1",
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
const requestTimeout = Math.max(10000, Math.ceil((tarpitSeconds + 5) * 1000));
const server = createServer({headersTimeout: 5000, requestTimeout}, handler);
server.listen(port, host, () => {
  console.log("Decoy ready on " + host + ":" + server.address().port);
});
