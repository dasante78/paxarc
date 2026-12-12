import { createEngine } from "./engine.js";

export function createGuard(options) {
  const engine = createEngine(options);

  function middleware(req, res, next) {
    const decision = engine.begin(req, req.path, req.socket?.remoteAddress);
    if (!decision.status) {
      res.once("finish", () => decision.record(res.statusCode));
      return next();
    }
    res.statusCode = decision.status;
    res.setHeader("Cache-Control", "no-store");
    if (decision.retry) res.setHeader("Retry-After", String(decision.retry));
    decision.record(decision.status);
    res.end();
  }

  return { middleware, get events() { return engine.events; }, reset: engine.reset };
}
