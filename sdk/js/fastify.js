import { install } from "./install.js";

export function installFastify(app, options) {
  const {engine,guard}=install(options);

  app.addHook("onRequest", (request, reply, done) => {
    const { url, socket } = request.raw;
    const path = url.split("?", 1)[0];
    const pending = engine.begin(request, path, socket.remoteAddress);
    function respond(decision) {
      // Capture the final status, including error responses and onSend changes.
      if (reply.raw.destroyed || reply.raw.writableEnded) return;
      reply.raw.once("finish", () => decision.record(reply.raw.statusCode));
      if (!decision.status) return done();

      reply.code(decision.status).header("Cache-Control", "no-store");
      if (decision.retry) reply.header("Retry-After", String(decision.retry));
      reply.send();
    }
    if(pending?.then) pending.then(respond).catch(done);
    else respond(pending);
  });
  if(options?.adaptive!==undefined) app.addHook("onClose", async ()=>guard.close());
  return guard;
}
