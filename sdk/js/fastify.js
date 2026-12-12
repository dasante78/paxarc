import { createEngine } from "./engine.js";

export function installFastify(app, options) {
  const engine = createEngine(options);

  app.addHook("onRequest", (request, reply, done) => {
    const { url, socket } = request.raw;
    const path = url.split("?", 1)[0];
    const decision = engine.begin(request, path, socket.remoteAddress);

    // Capture the final status, including error responses and onSend changes.
    reply.raw.once("finish", () => decision.record(reply.raw.statusCode));
    if (!decision.status) return done();

    reply.code(decision.status).header("Cache-Control", "no-store");
    if (decision.retry) reply.header("Retry-After", String(decision.retry));
    reply.send();
  });

  return { get events() { return engine.events; }, reset: engine.reset };
}
