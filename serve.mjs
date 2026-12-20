// Optional standalone server. Put a same-host HTTPS reverse proxy in front for remote use.
import {createServer} from "node:http";
import {protect} from "@paxarc/basic";

const port = Number(process.env.PORT || 8040);
const handler = protect({
  repo: process.env.PAXARC_REPO || "local",
  webhook: process.env.PAXARC_WEBHOOK || undefined,
});
const server = createServer({headersTimeout: 5000, requestTimeout: 10000}, handler);
server.listen(port, "127.0.0.1", () => {
  console.log("Arcade ready at http://127.0.0.1:" + server.address().port + "/_arcade/");
});
