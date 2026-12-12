import express from "express";
import { createGuard, type GuardEvent } from "@paxarc/basic";

const app = express();
const guard = createGuard({
  mode: "monitor",
  sensitive: ["/billing"] as const,
  principal: req => req.socket.remoteAddress ?? null,
  denied: () => false,
  sink: async event => { console.log(event.reason); },
});
app.use(guard.middleware);
const history: readonly GuardEvent[] = guard.events;
guard.reset();
// @ts-expect-error Responses from the ownership hook must be synchronous booleans.
createGuard({ denied: async () => false });
// @ts-expect-error Guard events cannot be modified.
history[0].status = 201;

import Fastify from "fastify";
import { installFastify } from "@paxarc/basic/fastify";

const fastify = Fastify();
const fastifyGuard = installFastify(fastify, {
  principal: req => req.raw.socket.remoteAddress ?? null,
});
const fastifyHistory: readonly GuardEvent[] = fastifyGuard.events;
fastifyGuard.reset();
