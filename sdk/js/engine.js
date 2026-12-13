import { createHmac, randomBytes } from "node:crypto";
import { performance } from "node:perf_hooks";
import { SignalSchema } from "./contracts.js";

const emptySignals = Object.freeze({});

function bounded(name, value, max) {
  if (!Number.isInteger(value) || value < 1 || value > max) {
    throw new RangeError(`${name} must be an integer from 1 to ${max}`);
  }
}

function classify(bucket, denied, failures, limit) {
  if (denied) return "ownership";
  if (bucket.failures >= failures) return "auth_limit";
  if (bucket.requests > limit) return "rate_limit";
  return "normal";
}

// No logging callback may change the response or leak a rejected promise.
function observe(callback, onError = () => {}) {
  try {
    const result = callback();
    if (result?.then) Promise.resolve(result).catch(onError);
  } catch {
    onError();
  }
}

function syncValue(value, name) {
  if (typeof value?.then === "function") {
    Promise.resolve(value).catch(() => {});
    throw new TypeError(`${name} must be synchronous`);
  }
  return value;
}

function matchPath(encodedPath, paths) {
  if (paths.size) {
    try {
      const path = decodeURIComponent(encodedPath);
      if (paths.has(path)) return path;
    } catch {
      // Malformed escapes stay in the ordinary bucket. The app handles routing.
    }
  }
  return "*";
}

export function createEngine({
  mode = "monitor", limit = 120, failures = 5, window = 60, capacity = 10000,
  sensitive = [], principal = () => null, denied = () => false,
  clock = () => performance.now() / 1000, sink, logger = console,
  signalSchema, signalProvider, inbox, defense, scope, onDefenseEvent,
} = {}) {
  if (!["monitor", "alert", "protect"].includes(mode)) {
    throw new TypeError("Unknown mode");
  }
  bounded("limit", limit, 100000);
  bounded("failures", failures, 500);
  bounded("window", window, 3600);
  bounded("capacity", capacity, 100000);
  if (!Array.isArray(sensitive) || [...sensitive].some(
    path => typeof path !== "string" || !path.startsWith("/")
  )) {
    throw new TypeError("sensitive must be an array of absolute paths");
  }
  if ([principal, denied, clock].some(hook => typeof hook !== "function") ||
      (sink !== undefined && typeof sink !== "function")) {
    throw new TypeError("Guard hooks must be functions");
  }
  if (typeof logger?.warn !== "function" || typeof logger.error !== "function") {
    throw new TypeError("logger must supply warn and error");
  }
  if ((signalSchema !== undefined || signalProvider !== undefined) &&
      (!(signalSchema instanceof SignalSchema) || typeof signalProvider !== "function")) {
    throw new TypeError("Pair signalSchema with a synchronous signalProvider");
  }
  if (inbox !== undefined && typeof inbox?.submit !== "function") {
    throw new TypeError("inbox must supply submit");
  }

  if ((defense !== undefined || scope !== undefined || onDefenseEvent !== undefined) &&
      (typeof defense?.begin !== "function" || typeof scope !== "function" ||
        (onDefenseEvent !== undefined && typeof onDefenseEvent !== "function"))) {
    throw new TypeError("Pair a Defense with a synchronous scope hook and optional onDefenseEvent callback");
  }

  const paths = new Set(sensitive);
  const key = randomBytes(32);
  const buckets = new Map();
  const history = [];

  function emit(fields, request, ticket) {
    let values = emptySignals;
    let signals = emptySignals;
    if (signalProvider && fields.action !== "reset") {
      try {
        const supplied = syncValue(signalProvider(request), "signalProvider");
        values = Object.freeze(signalSchema.validate(supplied));
        signals = Object.freeze(signalSchema.project(values, "log"));
      } catch {
        values = emptySignals;
        observe(() => logger.error("Paxarc discarded invalid custom signals"));
      }
    }
    const event = Object.freeze({
      schema_version: "1.0", timestamp: Math.floor(Date.now() / 1000), ...fields, signals,
    });
    if (ticket) {
      try {
        const id = ticket.record(event, window);
        if (onDefenseEvent) observe(() => onDefenseEvent(id,event),
          () => observe(() => logger.error("Paxarc defense event callback failed")));
      } catch {
        observe(() => logger.error("Paxarc defense event storage failed"));
      }
    }
    if (inbox && fields.action !== "reset") {
      observe(() => inbox.submit(event, values, signalSchema, window),
        () => observe(() => logger.error("Paxarc advisory enqueue failed")));
    }
    if (history.length === 1000) history.shift();
    history.push(event);
    if (mode !== "monitor" && event.reason !== "normal") {
      observe(() => logger.warn("Paxarc", event));
    }
    if (sink) {
      observe(() => sink(event), () => observe(() => logger.error("Paxarc event sink failed")));
    }
  }

  function reset() {
    buckets.clear();
    emit({
      actor: "operator", route: "*", status: 0, requests: 0, failures: 0,
      reason: "reset", action: "reset", retry: 0,
    });
  }

  function begin(request, encodedPath, peer) {
    const user = syncValue(principal(request), "principal");
    if (user != null && !["string", "number", "bigint"].includes(typeof user)) {
      throw new TypeError("principal must return a stable ID or null");
    }
    const source = user == null ? `peer:${peer ?? "unknown"}` : `user:${user}`;
    const actor = createHmac("sha256", key).update(source).digest("hex").slice(0, 24);
    const route = matchPath(encodedPath, paths);
    const forbidden = syncValue(denied(request), "denied");
    if (typeof forbidden !== "boolean") throw new TypeError("denied must return a boolean");

    const now = syncValue(clock(), "clock");
    if (!Number.isFinite(now)) throw new TypeError("clock must return seconds");
    const id = actor + route;
    let bucket = buckets.get(id);
    // Reinsert on every use to keep the oldest entry first.
    buckets.delete(id);
    if (!bucket || bucket.expires <= now) {
      bucket = { expires: now + window, requests: 0, failures: 0 };
    }
    if (buckets.size >= capacity) buckets.delete(buckets.keys().next().value);
    buckets.set(id, bucket);

    const requests = ++bucket.requests;
    const base = classify(bucket, forbidden, failures, limit);
    const identity = scope ? syncValue(scope(request), "scope") : null;
    let ticket = null;
    if (identity !== null) {
      try {
        ticket = defense.begin(identity, mode === "protect");
      } catch (error) {
        if (error?.code !== "ERR_SQLITE_ERROR") throw error;
        observe(() => logger.error("Paxarc defense store unavailable, using local rules"));
      }
    }
    const reason = base === "normal" && ticket ? ticket.reason : base;
    const retry = reason === "rate_limit" || reason === "auth_limit"
      ? Math.ceil(bucket.expires - now) : base === "normal" ? ticket?.retry ?? 0 : 0;
    const block = mode === "protect" && reason !== "normal";
    const status = block ? (retry ? 429 : 403) : 0;

    // Keep the original bucket even if a concurrent request starts a new window.
    let recorded = false;
    function record(responseStatus) {
      if (recorded) return;
      recorded = true;
      const failed = !block && (responseStatus === 401 || responseStatus === 403);
      if (failed) bucket.failures++;
      const label = reason === "normal" && failed ? "auth_failure" : reason;
      const action = reason === "normal"
        ? (failed ? "flag" : "allow")
        : (block ? "block" : "would_block");
      emit({
        actor, route, status: responseStatus, requests, failures: bucket.failures,
        reason: label, action, retry,
      }, request, ticket);
    }
    return { status, retry, record };
  }

  return { begin, get events() { return history.slice(); }, reset };
}
