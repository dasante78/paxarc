import { performance } from "node:perf_hooks";
import { SignalSchema, finding } from "./contracts.js";

const emptySchema = new SignalSchema();
const flags = ["auth_failure", "auth_limit", "rate_limit", "ownership", "adaptive_block", "operation_limit", "tenant_limit",
  "live_block","live_throttle","live_flag","live_shadow","live_unavailable","coordinator_unavailable"];
const labels = ["normal", "suspicious", "uncertain"];

function integer(name, value, min, max) {
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new RangeError(`${name} must be an integer from ${min} to ${max}`);
  }
}

// Reject misspelled limits and destinations instead of using defaults.
function options(input, allowed) {
  if (!input || typeof input !== "object" ||
      ![Object.prototype, null].includes(Object.getPrototypeOf(input))) {
    throw new TypeError("Expected a plain review configuration");
  }
  const result = Object.create(null);
  for (const key of Reflect.ownKeys(input)) {
    const field = Object.getOwnPropertyDescriptor(input, key);
    if (!allowed.includes(key) || !field?.enumerable || !Object.hasOwn(field, "value")) {
      throw new TypeError("Unexpected review options");
    }
    result[key] = field.value;
  }
  return result;
}

function snapshot({ requests, failures, status, reason, route }, schema, window) {
  integer("window", window, 1, 3600);
  if (!(schema instanceof SignalSchema)) throw new TypeError("Expected a SignalSchema");
  if (![requests, failures, status].every(Number.isSafeInteger) ||
      typeof route !== "string" || typeof reason !== "string") {
    throw new TypeError("Expected integer counters and status, string route and reason");
  }
  return {
    requests, failures, status,
    route: route === "*" ? "*" : "sensitive",
    reason: flags.includes(reason) || reason === "normal" || reason === "reset"
      ? reason : "unknown_reason",
  };
}

function guardFinding(reason) {
  let label = "suspicious";
  if (reason === "normal") label = "normal";
  if (reason === "reset") label = "skipped";
  if (["unknown_reason","live_unavailable","coordinator_unavailable"].includes(reason)) label = "unavailable";
  return finding({ layer: "0", source: "guard", label, evidence: [reason] });
}

function checkedStage(stage) {
  const {
    layer, source, model, destination = "local", when = "always", prompt = "Review this event",
  } = options(stage, ["layer", "source", "model", "destination", "when", "prompt"]);
  finding({ layer, source, label: "skipped" });
  if (layer === "0") throw new TypeError("Layer 0 is reserved for the guard");
  if (!["local", "remote"].includes(destination)) throw new TypeError("Invalid destination");
  if (typeof model?.analyze !== "function") throw new TypeError("Expected a model with analyze");
  if (model.remoteRequired !== undefined && typeof model.remoteRequired !== "boolean") {
    throw new TypeError("remoteRequired must be a boolean");
  }
  if (model.remoteRequired && destination !== "remote") {
    throw new TypeError("Network reviewers require a remote destination");
  }
  if (!["always", "flagged", "uncertain"].includes(when)) {
    throw new TypeError("Invalid review condition");
  }
  if (typeof prompt !== "string" || !prompt.length || prompt.length > 8192 ||
      [...prompt].length > 4096) {
    throw new TypeError("Expected a prompt of 1 to 4096 characters");
  }
  return Object.freeze({ layer, source, model, destination, when, prompt });
}

export class Statistics {
  constructor(mean = 40, sd = 15) {
    if (!Number.isFinite(mean) || !Number.isFinite(sd) || sd <= 0) {
      throw new RangeError("Expected a finite mean and positive standard deviation");
    }
    this.mean = mean;
    this.sd = sd;
    Object.freeze(this);
  }

  analyze({ requests }) {
    return (requests - this.mean) / this.sd >= 3 ? "suspicious" : "normal";
  }
}

export class Pipeline {
  #active = 0;

  constructor(stages, config = {}) {
    const { maxCalls = 4, timeout = 2, strategy = "cascade" } =
      options(config, ["maxCalls", "timeout", "strategy"]);
    if (!Array.isArray(stages) || stages.length > 16) {
      throw new TypeError("Expected an array of up to 16 stages");
    }
    integer("maxCalls", maxCalls, 0, 16);
    if (!Number.isFinite(timeout) || timeout <= 0 || timeout > 60) {
      throw new RangeError("Expected a positive timeout of at most 60 seconds");
    }
    if (!["cascade", "parallel"].includes(strategy)) throw new TypeError("Invalid strategy");
    this.stages = Object.freeze(Array.from(stages, checkedStage));
    this.maxCalls = maxCalls;
    this.timeout = timeout;
    this.strategy = strategy;
    Object.freeze(this);
  }

  async #review({ layer, source, model, prompt, destination }, signals) {
    const unavailable = code => finding({ layer, source, label: "unavailable", evidence: [code] });
    if (this.#active >= this.maxCalls) return unavailable("capacity");
    this.#active++;
    const controller = new AbortController();
    const duration = this.timeout * 1000;
    const deadline = performance.now() + duration;
    const expired = () => {
      controller.abort();
      return unavailable("timeout");
    };

    // Only settlement of the underlying call releases capacity. A reviewer
    // may ignore the abort and fail long after run() has returned.
    const work = Promise.resolve().then(async () => {
      try {
        if (model.remoteRequired && destination !== "remote") return unavailable("review_failed");
        const label = await model.analyze(signals, prompt, controller.signal);
        return labels.includes(label) ? finding({ layer, source, label }) : unavailable("invalid_label");
      } catch {
        return unavailable("review_failed");
      } finally {
        this.#active--;
      }
    });
    let timer;
    try {
      const timeout = new Promise(resolve => {
        timer = setTimeout(() => resolve(expired()), duration);
      });
      const result = await Promise.race([work, timeout]);
      // A synchronous reviewer can block both the event loop and its timer.
      return !controller.signal.aborted && performance.now() >= deadline ? expired() : result;
    } finally {
      clearTimeout(timer);
    }
  }

  async run(event, config = {}) {
    const { schema = emptySchema, values = {}, window = 60 } =
      options(config, ["schema", "values", "window"]);
    const { requests, failures, status, route, reason } = snapshot(event, schema, window);
    const checked = schema.validate(values);
    const core = { requests, failures, status, sensitive: route !== "*", window };
    const guard = guardFinding(reason);
    let latest = guard;
    let flagged = guard.label === "suspicious";
    let remaining = this.maxCalls;

    const assess = stage => {
      const { layer, source, when, destination } = stage;
      const skip = code => finding({ layer, source, label: "skipped", evidence: [code] });
      if (guard.label === "skipped") return skip("reset");
      if (when === "flagged" && !flagged) return skip("condition");
      if (when === "uncertain" && latest.label !== "uncertain") return skip("condition");
      if (!remaining) return skip("budget");
      remaining--;
      return this.#review(stage, { ...core, ...schema.project(checked, destination) });
    };

    if (this.strategy === "parallel") {
      // Select all stages against the guard before model callbacks run.
      return Object.freeze([guard, ...await Promise.all(this.stages.map(assess))]);
    }
    const findings = [guard];
    for (const stage of this.stages) {
      const result = await assess(stage);
      findings.push(result);
      if (result.label !== "skipped") {
        latest = result;
        flagged ||= result.label === "suspicious";
      }
    }
    return Object.freeze(findings);
  }
}

export class ReviewInbox {
  #queue = [];
  #dropped = 0;

  constructor(config = {}) {
    const { maxPending = 256, flaggedOnly = true } = options(config, ["maxPending", "flaggedOnly"]);
    integer("maxPending", maxPending, 1, 10000);
    if (typeof flaggedOnly !== "boolean") throw new TypeError("flaggedOnly must be a boolean");
    this.maxPending = maxPending;
    this.flaggedOnly = flaggedOnly;
    Object.freeze(this);
  }

  get pending() { return this.#queue.length; }
  get dropped() { return this.#dropped; }

  submit(event, values = {}, schema = emptySchema, window = 60) {
    if (event.reason === "reset" || (this.flaggedOnly && event.reason === "normal")) return false;
    const reduced = snapshot(event, schema, window);
    const checked = schema.validate(values);
    const approved = { ...schema.project(checked, "local"), ...schema.project(checked, "remote") };
    if (this.pending >= this.maxPending) {
      this.#dropped++;
      return false;
    }
    this.#queue.push({ event: reduced, values: approved, schema, window });
    return true;
  }

  async drain(pipeline, config = {}) {
    const { limit = 32 } = options(config, ["limit"]);
    integer("limit", limit, 1, 10000);
    if (!(pipeline instanceof Pipeline)) throw new TypeError("Expected a Pipeline");
    const count = Math.min(this.pending, limit);
    const results = [];
    for (let i = 0; i < count && this.pending; i++) {
      const { event, values, schema, window } = this.#queue.shift();
      results.push(await pipeline.run(event, { values, schema, window }));
    }
    return Object.freeze(results);
  }
}
