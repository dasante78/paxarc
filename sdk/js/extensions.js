import {AsyncLocalStorage} from "node:async_hooks";
import {randomBytes} from "node:crypto";

const opaque = () => randomBytes(16).toString("hex");
const namePattern = /^[a-z][a-z0-9-]{0,19}$/;
const label = /^[a-z][a-z0-9_.-]{0,47}$/;
const text = /^[A-Za-z0-9][A-Za-z0-9 .,()_-]{0,159}$/;
const fields = ["resource", "method", "game", "actions", "count", "bytes_sent", "window_seconds", "moves_count", "elapsed_seconds"];
const valid = (pattern, value) => typeof value === "string" && pattern.test(value);
const plain = value => value !== null && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype;

// Only the SDK adapter can submit built-in records.
const connect = Symbol("connect");

export function bindExtensions(extensions, service) {
  if (extensions == null) return {pages: {}, accept: null};
  if (!(extensions instanceof Extensions)) throw new TypeError("Use Extensions for this service");
  return extensions[connect](service);
}

export class Extensions {
  #service;
  #mode;
  #sealed = false;
  #decoys = new Map();
  #detectors = new Map();
  #policies = new Map();
  #destinations = new Map();
  #failures = {};
  #active = new AsyncLocalStorage();

  constructor({service, mode = "observe"} = {}) {
    if (!valid(/^[A-Za-z0-9_.-]{1,80}$/, service)) throw new Error("Use a short service label");
    if (!["observe", "enforce"].includes(mode)) throw new Error("Choose observe or enforce");
    this.#service = service;
    this.#mode = mode;
  }

  #add(registry, name, value) {
    if (this.#sealed) throw new Error("Register extensions before first use");
    if (!valid(namePattern, name) || registry.has(name) || registry.size >= 16)
      throw new Error("Choose up to 16 distinct short extension names per kind");
    if (registry !== this.#decoys) {
      if (typeof value !== "function" || (registry !== this.#destinations && value.constructor?.name === "AsyncFunction"))
        throw new TypeError("Provide a callback. Rules must be synchronous");
      if (registry === this.#destinations)
        value = {callback: value, pending: [], errors: 0, dropped: 0, worker: null};
    }
    registry.set(name, value);
    return this;
  }

  decoy(name, page) {
    if (!plain(page) || Object.keys(page).sort().join(",") !== "data,title" ||
        !valid(text, page.title) || !plain(page.data)) throw new Error("Provide a title and data");
    const entries = Object.entries(page.data);
    if (!entries.length || entries.length > 12 || !entries.every(([k, v]) => valid(namePattern, k) && valid(text, v)))
      throw new Error("Use 1–12 short fictional text fields");
    return this.#add(this.#decoys, name, {title: page.title, data: Object.fromEntries(entries)});
  }

  detector(name, callback) { return this.#add(this.#detectors, name, callback); }
  policy(name, callback) { return this.#add(this.#policies, name, callback); }
  destination(name, callback) { return this.#add(this.#destinations, name, callback); }

  async #drain(sink) {
    // Yield before invoking a sink. Each destination drains independently.
    await new Promise(resolve => setImmediate(resolve));
    const deliver = sink.callback;
    while (sink.pending.length) {
      try { await deliver(structuredClone(sink.pending[0])); }
      catch { sink.errors++; }
      sink.pending.shift();
    }
    sink.worker = null;
  }

  #enqueue(event) {
    for (const sink of this.#destinations.values()) {
      if (sink.pending.length >= 32) { sink.dropped++; continue; }
      sink.pending.push(event);
      sink.worker ??= this.#drain(sink);
    }
  }

  async flush(timeout = 3) {
    const workers = [...this.#destinations.values()].map(s => s.worker).filter(Boolean);
    if (!workers.length) return true;
    let timer;
    try {
      return await Promise.race([
        Promise.all(workers).then(() => true),
        new Promise(resolve => { timer = setTimeout(() => resolve(false), timeout * 1000); }),
      ]);
    } finally { clearTimeout(timer); }
  }

  stats() {
    return {failures: {...this.#failures}, destinations: Object.fromEntries(
      [...this.#destinations].map(([name, s]) => [name, {pending: s.pending.length, errors: s.errors, dropped: s.dropped}])
    )};
  }

  #evaluate(rules, kind, event) {
    const hits = [], errors = [];
    for (const [name, rule] of rules) {
      try {
        const result = rule(structuredClone(event));
        if (typeof result !== "boolean") {
          if (result?.then) Promise.resolve(result).catch(() => {});
          throw new TypeError("Rules must return a boolean");
        }
        if (result) hits.push(name);
      } catch { errors.push(kind + "." + name); }
    }
    event.errors.push(...errors);
    return hits;
  }

  #dispatch(type, evidence, correlation, at) {
    this.#sealed = true;
    const operation = type === "paxarc.operation";
    if (this.#active.getStore()) {
      if (operation) throw new Error("Do not call blocked from a callback");
      return;
    }
    return this.#active.run(true, () => {
      const event = {version: 1, id: opaque(), type, at, service: this.#service, correlation, evidence,
        matches: [], vetoes: [], errors: [], decision: null, mode: operation ? this.#mode : null};
      event.matches = this.#evaluate(this.#detectors, "detector", event);
      if (operation) {
        event.vetoes = this.#evaluate(this.#policies, "policy", event);
        event.decision = "no_veto";
        if (event.vetoes.length || (this.#policies.size && event.errors.length))
          event.decision = this.#mode === "enforce" ? "block" : "would_block";
      }
      for (const key of event.errors) this.#failures[key] = (this.#failures[key] ?? 0) + 1;
      this.#enqueue(event);
      return event;
    });
  }

  [connect](service) {
    if (this.#service !== service) throw new Error("Use Extensions for this service");
    this.#sealed = true;
    const pages = Object.fromEntries([...this.#decoys].map(([key, value]) => ["x-" + key, structuredClone(value)]));
    const accept = record => {
      const correlation = {activity_id: record.id};
      if (record.timeline) correlation.timeline_id = record.timeline.id;
      if (record.group) correlation.group = record.group;
      const evidence = Object.fromEntries(fields.filter(k => record[k] !== undefined).map(k => [k, record[k]]));
      this.#dispatch(record.event, evidence, correlation, record.at);
    };
    return {pages, accept};
  }

  #emit(type, evidence) {
    return this.#dispatch(type, evidence, {activity_id: opaque()}, new Date().toISOString());
  }

  test() { return structuredClone(this.#emit("paxarc.test", {})); }

  // Additional veto only. Call after authentication and authorization.
  blocked(operation, signals = []) {
    if (!valid(label, operation) || !Array.isArray(signals) || signals.length > 16 ||
        ![...signals].every(s => valid(label, s)) || new Set(signals).size !== signals.length)
      throw new Error("Use fixed server-owned operation and signal labels");
    return this.#emit("paxarc.operation", {operation, signals: [...signals]}).decision === "block";
  }
}
