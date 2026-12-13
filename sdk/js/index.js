import { install } from "./install.js";
export { Live } from "./live.js";
export { Behavior } from "./behavior.js";
export { RemoteDefense } from "./coordinator.js";

export function createGuard(options) {
  const {engine,guard}=install(options);

  function middleware(req, res, next) {
    const pending = engine.begin(req, req.path, req.socket?.remoteAddress);
    function respond(decision) {
      if (res.destroyed || res.writableEnded) return;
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
    return pending?.then ? pending.then(respond).catch(next) : respond(pending);
  }

  guard.middleware=middleware;
  return guard;
}

export function protect(options) {
  const guard=createGuard(options);
  const {middleware}=guard;
  for(const key of ["events","reset","live","defense","close"]) {
    Object.defineProperty(middleware,key,{get:()=>guard[key]});
  }
  return middleware;
}
