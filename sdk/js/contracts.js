// Optional application facts and advisory results. No request or transport dependencies.
const reserved = new Set([
  "schema_version", "signals", "requests", "failures", "status", "sensitive", "window",
  "actor", "route", "path", "reason", "action", "timestamp", "retry",
]);
const credential = /password|passwd|passphrase|secret|authorization|cookie|credential|apikey|accesskey|privatekey|sessionid|bearer|token|^(?:auth|session|pwd|pass|jwt|key|pin|otp|csrf|xsrf)$/;
const destinations = ["local", "log", "remote"];

// Snapshot data properties once. Accessors, symbols and hidden fields are not JSON data.
function record(input, keys) {
  if (!input || typeof input !== "object" ||
      ![Object.prototype, null].includes(Object.getPrototypeOf(input))) {
    throw new TypeError("Expected a plain object");
  }
  const values = Object.create(null);
  for (const key of Reflect.ownKeys(input)) {
    const descriptor = Object.getOwnPropertyDescriptor(input, key);
    if (!keys.includes(key) || !descriptor?.enumerable || !Object.hasOwn(descriptor, "value")) {
      throw new TypeError("Unexpected field");
    }
    values[key] = descriptor.value;
  }
  return values;
}

function list(input, max) {
  if (!Array.isArray(input) || input.length > max) throw new TypeError("Invalid list");
  const copy = [];
  for (let i = 0; i < input.length; i++) {
    const item = Object.getOwnPropertyDescriptor(input, i);
    if (!item || !Object.hasOwn(item, "value")) throw new TypeError("Invalid list item");
    copy.push(item.value);
  }
  return copy;
}

function definition(input) {
  const row = record(input, ["name", "kind", "destinations"]);
  const { name, kind } = row;
  if (typeof name !== "string" || !/^[a-z][a-z0-9_]{0,63}$/.test(name) ||
      reserved.has(name) || credential.test(name.replaceAll("_", ""))) {
    throw new TypeError("Invalid or reserved signal name");
  }
  if (!["bool", "int", "float", "str"].includes(kind)) throw new TypeError("Unknown signal kind");
  const targets = "destinations" in row ? list(row.destinations, destinations.length) : ["local"];
  if (!targets.length || new Set(targets).size !== targets.length ||
      targets.some(target => !destinations.includes(target))) {
    throw new TypeError("Invalid signal destinations");
  }
  return Object.freeze({ name, kind, destinations: Object.freeze(targets) });
}

function accepts(kind, value) {
  switch (kind) {
    case "bool": return typeof value === "boolean";
    case "int": return Number.isSafeInteger(value);
    case "float": return Number.isFinite(value);
    case "str":
      // Like Python str.isprintable(), allow ASCII space but no other separators or controls.
      return typeof value === "string" && value.length <= 256 && [...value].length <= 128 &&
        !/(?! )[\p{C}\p{Z}]/u.test(value);
  }
}

export class SignalSchema {
  #names;

  constructor(fields = []) {
    this.fields = Object.freeze(list(fields, 32).map(definition));
    this.#names = this.fields.map(field => field.name);
    if (new Set(this.#names).size !== this.fields.length) throw new TypeError("Duplicate signal name");
    Object.freeze(this);
  }

  validate(values) {
    const checked = record(values, this.#names);
    for (const { name, kind } of this.fields) {
      if (name in checked && !accepts(kind, checked[name])) {
        throw new TypeError("Invalid signal type or value");
      }
    }
    return { ...checked };
  }

  project(values, destination) {
    if (!destinations.includes(destination)) throw new TypeError("Unknown signal destination");
    const checked = this.validate(values);
    const result = {};
    for (const field of this.fields) {
      if (field.destinations.includes(destination) && Object.hasOwn(checked, field.name)) {
        result[field.name] = checked[field.name];
      }
    }
    return result;
  }

  toJSON() {
    return this.fields.map(({ name, kind, destinations }) => ({ name, kind, destinations: [...destinations] }));
  }
}

function identifier(value) {
  return typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(value);
}

export function finding(input) {
  return readFinding(input, false);
}

export function parseFinding(input) {
  return readFinding(input, true);
}

function readFinding(input, requireVersion) {
  const row = record(input, [
    "schema_version", "layer", "source", "label", "evidence", "score", "recommendation",
  ]);
  const { layer, source, label } = row;
  if ((requireVersion || "schema_version" in row) && row.schema_version !== "1.0") {
    throw new TypeError("Unsupported finding schema");
  }
  if (!["0", "1", "1.5", "2", "3", "4"].includes(layer)) throw new TypeError("Invalid layer");
  if (!identifier(source)) throw new TypeError("Invalid source identifier");
  if (!["normal", "suspicious", "uncertain", "unavailable", "skipped"].includes(label)) {
    throw new TypeError("Invalid label");
  }
  const evidence = "evidence" in row ? list(row.evidence, 16) : [];
  if (!evidence.every(identifier)) throw new TypeError("Invalid evidence identifier");
  const score = "score" in row ? row.score : null;
  if (score !== null && (!Number.isFinite(score) || score < 0 || score > 1)) {
    throw new TypeError("Score must be a finite number in [0, 1]");
  }
  const recommendation = "recommendation" in row ? row.recommendation : "none";
  if (!["none", "review", "notify"].includes(recommendation)) throw new TypeError("Invalid recommendation");
  return Object.freeze({
    schema_version: "1.0", layer, source, label, evidence: Object.freeze(evidence), score, recommendation,
  });
}

export function summarize(findings) {
  const labels = new Set();
  for (const input of findings) labels.add(finding(input).label);
  if (!labels.size) return "unavailable";
  if (labels.has("suspicious")) return "suspicious";
  return labels.size === 1 && labels.has("normal") ? "normal" : "uncertain";
}
