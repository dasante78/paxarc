import express from "express";
import { createGuard } from "@paxarc/basic";

const app = express();
const guard = createGuard({
  mode: process.argv.includes("--protect") ? "protect" : "monitor",
  sink: ({ requests, status, reason, action }) => console.log({ requests, status, reason, action }),
});

app.use(guard.middleware);
app.get("/private", (_req, res) => res.sendStatus(401));
app.listen(8040, "127.0.0.1", () => console.log("Try http://127.0.0.1:8040/private"));
