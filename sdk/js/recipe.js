import { types } from "node:util";
import { Pipeline } from "./pipeline.js";

function plain(value) {
  if (!value || typeof value !== "object" || types.isProxy(value) ||
      ![Object.prototype, null].includes(Object.getPrototypeOf(value))) {
    throw new TypeError("Expected a plain object");
  }
}

function field(object, key) {
  const entry = Object.getOwnPropertyDescriptor(object, key);
  if (!entry?.enumerable || !Object.hasOwn(entry, "value") || entry.value === undefined) {
    throw new TypeError("Expected an explicit data field");
  }
  return entry.value;
}

// Read only own data properties. Never spread arbitrary recipe keys into a stage.
function record(input, required, optional = []) {
  plain(input);
  const row = Object.create(null);
  for (const key of Reflect.ownKeys(input)) {
    if (!required.includes(key) && !optional.includes(key)) throw new TypeError("Unexpected field");
    row[key] = field(input, key);
  }
  if (!required.every(key => Object.hasOwn(row, key))) throw new TypeError("Missing field");
  return row;
}

export function loadRecipe(data, registry) {
  const { schema_version, strategy, max_calls, timeout, stages } =
    record(data, ["schema_version", "strategy", "max_calls", "timeout", "stages"]);
  if (schema_version !== "1.0") throw new TypeError("Unsupported recipe schema");
  if (types.isProxy(stages) || !Array.isArray(stages) || stages.length > 16 ||
      Reflect.ownKeys(stages).length !== stages.length + 1) {
    throw new TypeError("Expected an array of up to 16 stages");
  }
  plain(registry);
  const bound = [];
  const used = new Set();
  for (let i = 0; i < stages.length; i++) {
    const { layer, source, when } = record(field(stages, i), ["layer", "source", "when"]);
    if (typeof source !== "string" || !Object.hasOwn(registry, source)) {
      throw new TypeError("Unknown reviewer");
    }
    const reviewer = record(field(registry, source), ["layer", "model"], ["destination", "prompt"]);
    if (reviewer.layer !== layer) throw new TypeError("Reviewer unavailable for this layer");
    if (used.has(reviewer.model)) throw new TypeError("Duplicate reviewer");
    used.add(reviewer.model);
    bound.push({ ...reviewer, source, when });
  }
  return new Pipeline(bound, { strategy, maxCalls: max_calls, timeout });
}
