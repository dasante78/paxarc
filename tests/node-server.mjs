import {createServer} from "node:http";
import {protect} from "@paxarc/basic";

const arcade = protect({repo: "test/fixture"});
const server = createServer((req, res) => arcade(req, res, () => {
  res.statusCode = 202;
  req.pipe(res);
}));
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
