// Opt-in, process-local restriction on explicitly guarded, authenticated actions.
import {createHmac, randomBytes} from "node:crypto";
import {alerts} from "./alerts.js";
import {PermissionMonitor} from "./detect.js";

const valid = value => typeof value === "string" && /^[A-Za-z0-9_.:-]{1,128}$/.test(value);
function validate(scope) {
  const {workspace, account, client} = scope ?? {};
  if ([workspace, account, client].every(valid)) return {workspace, account, client};
}

export class SessionGuard {
  #secret = randomBytes(32);
  #pending = new Map();
  #active = new Map();
  #actions;
  #threshold;
  #identify;
  #enforce;
  #notify;
  #missingUntil = 0;

  constructor({service, actions, identify, mode = "observe", threshold = 4, webhook, extensions} = {}) {
    if (!["observe", "enforce"].includes(mode)) throw new Error("Choose observe or enforce");
    if (typeof identify !== "function" || identify.constructor?.name === "AsyncFunction")
      throw new TypeError("Provide a synchronous server identity lookup");
    this.monitor = new PermissionMonitor({service, actions, threshold, webhook, extensions});
    this.#actions = new Set(actions);
    this.#threshold = threshold;
    this.#identify = identify;
    this.#enforce = mode === "enforce";
    this.#notify = alerts(service, undefined, webhook, 0, false, extensions);
  }

  #identity(req) {
    try {
      const scope = this.#identify(req);
      if (scope instanceof Promise) { scope.catch(() => {}); return; }
      return validate(scope);
    } catch { return; }
  }

  #key(scope) {
    if (!scope) return;
    return createHmac("sha256", this.#secret)
      .update([scope.workspace, scope.account, scope.client].join("\0")).digest("hex");
  }

  _jobOwner(req) { return this.#key(this.#identity(req)); }

  denied(req, action) {
    const scope = this.#identity(req);
    if (!scope || !this.#actions.has(action)) return;
    this.monitor.denied({...scope, action});
    this._observe(this.#key(scope), action);
  }

  #emit(event, id) {
    try { this.#notify("paxarc.contain_" + event, id); }
    catch { /* Access decisions survive sink failures. */ }
  }

  #prune(now) {
    for (const store of [this.#pending, this.#active]) {
      for (const [key, item] of store) {
        if (item.until > now) break;
        store.delete(key);
      }
    }
  }

  _observe(key, action, job) {
    if (!key) return;
    const now = performance.now();
    this.#prune(now);
    if (this.#active.has(key)) return;
    const old = this.#pending.get(key);
    this.#pending.delete(key);
    const seen = old?.seen ?? new Map();
    for (const [label, at] of seen) if (at <= now - 60000) seen.delete(label);
    if (action) seen.set(action, now);
    const collected = job ? now : old?.collected;
    if (!job && collected > now - 60000) job = old.job;
    if (!job || seen.size < this.#threshold) {
      if (this.#pending.size >= 1024) this.#pending.delete(this.#pending.keys().next().value);
      this.#pending.set(key, {until: now + 60000, seen, collected, job});
      return;
    }
    if (this.#active.size >= 512) return this.#emit("capacity", job);
    this.#active.set(key, {until: now + 300000, job, reported: false});
    this.#emit(this.#enforce ? "start" : "observe", job);
  }

  blocked(req) {
    const key = this._jobOwner(req);
    if (!key) {
      const now = performance.now();
      if (now >= this.#missingUntil) {
        this.#missingUntil = now + 60000;
        this.#emit("unverified", randomBytes(16).toString("hex"));
      }
      return this.#enforce;
    }
    if (!this.#enforce) return false;
    this.#prune(performance.now());
    const entry = this.#active.get(key);
    if (!entry) return false;
    if (!entry.reported) {
      entry.reported = true;
      this.#emit("block", entry.job);
    }
    return true;
  }

  // Express middleware. Keep the normal authorization check on the route.
  protect = (req, res, next) => {
    if (!this.blocked(req)) return next();
    res.writeHead(403, {"Cache-Control": "no-store"});
    res.end("Access denied");
  };

  release(scope) {
    const key = this.#key(validate(scope));
    if (!key) throw new Error("Invalid identity");
    this.#prune(performance.now());
    this.#pending.delete(key);
    const entry = this.#active.get(key);
    if (!entry) return false;
    this.#active.delete(key);
    this.#emit("release", entry.job);
    return true;
  }
}
