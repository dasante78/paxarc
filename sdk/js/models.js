import { Statistics } from "./pipeline.js";

// Network adapters are explicitly remote, including loopback models.
const labels = ["normal", "suspicious", "uncertain"];
const maxBytes = 65536;
const labelSchema = {
  type: "object", properties: { label: { type: "string", enum: labels } },
  required: ["label"], additionalProperties: false,
};

function tokens(value) {
  if (!Number.isSafeInteger(value) || value < 1 || value > 4096) {
    throw new RangeError("maxTokens must be an integer between 1 and 4096");
  }
  return value;
}

function readLabel(text) {
  const value = JSON.parse(text);
  if (!value || Object.keys(value).length !== 1 || !labels.includes(value.label)) {
    throw new Error("Invalid model label");
  }
  return value.label;
}

async function post(url, body, headers, signal) {
  const timeout = AbortSignal.timeout(8000);
  const result = await fetch(url, {
    method: "POST", redirect: "error", credentials: "omit",
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    headers: { "content-type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
  if (!result.ok || Number(result.headers.get("content-length")) > maxBytes) {
    await result.body?.cancel();
    throw new Error("Reviewer request failed");
  }
  const pieces = [];
  let length = 0;
  for await (const piece of result.body) {
    length += piece.length;
    if (length > maxBytes) throw new Error("Oversized reviewer response");
    pieces.push(piece);
  }
  return JSON.parse(Buffer.concat(pieces).toString("utf8"));
}

export class ChatModel {
  remoteRequired = true;
  #token;
  constructor(endpoint, model, { ollama = false, token, maxTokens = ollama ? 128 : 512 } = {}) {
    const url = new URL(endpoint);
    const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    if (url.username || url.password || url.hash || (url.protocol !== "https:" && !(loopback && url.protocol === "http:"))) {
      throw new TypeError("Use HTTPS or loopback HTTP without URL credentials");
    }
    if (typeof model !== "string" || !model.trim() || typeof ollama !== "boolean" ||
      (token !== undefined && typeof token !== "string")) throw new TypeError("Invalid model settings");
    this.endpoint = url.href;
    this.model = model;
    this.ollama = ollama;
    this.#token = token;
    this.maxTokens = tokens(maxTokens);
    Object.freeze(this);
  }
  async analyze(signals, prompt, signal) {
    const messages = [
      {role:"system",content:prompt+' Return only JSON with one key "label" set to normal, suspicious or uncertain.'},
      {role:"user",content:JSON.stringify(signals)}
    ];
    const options = this.ollama ? {
      format:labelSchema,
      options:{num_predict:this.maxTokens,temperature:0,seed:27}
    } : {response_format:{type:"json_object"},max_tokens:this.maxTokens};
    const headers = this.#token ? {authorization:"Bearer "+this.#token} : {};
    const data = await post(this.endpoint, {model:this.model, messages, stream:false,...options},headers,signal);
    const result=this.ollama ? data : data.choices[0];
    if(this.ollama ? result.done===false || (result.done_reason!==undefined && result.done_reason!=="stop")
      : result.finish_reason!==undefined && result.finish_reason!=="stop") {
      throw new Error("Incomplete chat response");
    }
    return readLabel(result.message.content);
  }
}

class ChoiceModel {
  remoteRequired = true;
  #key;
  #provider;
  constructor(provider, apiKey) {
    this.#provider = provider;
    if (typeof apiKey !== "string" || !apiKey) throw new TypeError("A decision provider API key is required");
    this.#key = apiKey;
    Object.freeze(this);
  }
  async analyze(signals, prompt, signal) {
    const criteria = {
      normal:"The signals are consistent with ordinary use.",
      suspicious:"The pattern warrants operator review.",
      uncertain:"The signals are insufficient or conflicting."
    };
    const questions = {label:{type:"choice",instructions:prompt,criteria}};
    const result = this.#provider === "jev"
      ? await post("https://api.typesafe.ai/v1/systemone", {
          model:"jev-latest", state:signals, questions
        }, {authorization:"Bearer "+this.#key}, signal)
      : await post("https://generativelanguage.googleapis.com/v1beta/decisions", {
          model:"gemini-decision-1", input:JSON.stringify(signals), questions
        }, {"x-goog-api-key":this.#key}, signal);
    const answer = result.answers.label;
    if (answer.type !== "choice" || !labels.includes(answer.choice)) throw new Error("Invalid decision");
    return answer.choice;
  }
}

export class GeminiDecisionModel extends ChoiceModel {
  constructor({apiKey = process.env.GEMINI_API_KEY} = {}) {
    super("gemini",apiKey);
  }
}

export class DecisionModel extends ChoiceModel {
  constructor({apiKey = process.env.TYPESAFE_API_KEY} = {}) {
    super("jev",apiKey);
  }
}

// Native providers are pinned to their own API origins. No endpoint override
// or generic credential fallback may forward a hosted key to another service.
class HostedReviewer {
  remoteRequired = true;
  #key;
  constructor(provider, model, maxTokens, apiKey) {
    if (typeof apiKey !== "string" || !apiKey.trim()) throw new TypeError("Missing provider API key");
    this.#key = apiKey;
    this.provider = provider;
    this.model = model;
    this.maxTokens = tokens(maxTokens);
    Object.freeze(this);
  }

  async analyze(signals, prompt, signal) {
    const input = JSON.stringify(signals);
    if (this.provider === "openai") {
      const data = await post("https://api.openai.com/v1/responses", {
        model: this.model, store: false, instructions: prompt, input,
        max_output_tokens: this.maxTokens,
        text: { format: { type: "json_schema", name: "review", strict: true, schema: labelSchema } },
      }, { authorization: "Bearer " + this.#key }, signal);
      const messages = data.output?.filter(item => item.type === "message");
      const parts = messages?.[0]?.content;
      if (data.status !== "completed" || messages?.length !== 1 ||
          parts?.length !== 1 || parts[0].type !== "output_text") {
        throw new Error("Incomplete model response");
      }
      return readLabel(parts[0].text);
    }
    const data = await post("https://api.anthropic.com/v1/messages", {
      model: this.model, system: prompt, messages: [{role:"user", content:input}],
      max_tokens: this.maxTokens, output_config: {format:{type:"json_schema",schema:labelSchema}},
    }, { "x-api-key":this.#key, "anthropic-version":"2023-06-01" }, signal);
    if (data.stop_reason !== "end_turn" || data.content?.length !== 1 || data.content[0].type !== "text") {
      throw new Error("Incomplete model response");
    }
    return readLabel(data.content[0].text);
  }
}

/**
 * Built-in clients for a trusted deployment. Network models require explicit
 * remote field projection, even for Ollama. localOnly allows loopback Ollama with local model names.
 */
export function createReviewer(config = {}) {
  const { provider = "statistics", model, localOnly = true, maxTokens = 256 } = config;
  if (Object.keys(config).some(k => !["provider", "localOnly", "model", "maxTokens"].includes(k))) {
    throw new TypeError("Unknown reviewer setting");
  }
  if (typeof localOnly !== "boolean") throw new TypeError("Expected boolean localOnly");
  if (["statistics", "jev", "gemini"].includes(provider)) {
    if (model !== undefined || config.maxTokens !== undefined) {
      throw new TypeError("This reviewer has a fixed configuration");
    }
    if (provider === "statistics") return new Statistics();
  }
  if (localOnly && provider !== "ollama") throw new TypeError("Network providers require localOnly: false");
  if (provider === "jev") return new DecisionModel();
  if (provider === "gemini") return new GeminiDecisionModel();
  if (!["openai","anthropic","ollama","compatible"].includes(provider)) {
    throw new TypeError("Unknown reviewer provider");
  }
  const name = model ?? process.env.PAXARC_MODEL;
  if (typeof name !== "string" || !name.trim() || name.length>200) throw new TypeError("Set model or PAXARC_MODEL");
  if (provider === "ollama") {
    if (/[-:]cloud/i.test(name)) throw new TypeError("Use an installed Ollama model");
    const url = new URL(process.env.PAXARC_OLLAMA_URL ?? "http://127.0.0.1:11434/api/chat");
    if (!["127.0.0.1","[::1]"].includes(url.hostname) || url.pathname!=="/api/chat" || url.search || url.hash) {
      throw new TypeError("Ollama requires loopback /api/chat");
    }
    return new ChatModel(url, name, {ollama:true, maxTokens});
  }
  if (provider === "compatible") {
    const url = process.env.PAXARC_COMPATIBLE_URL;
    if (!url || new URL(url).protocol !== "https:" || new URL(url).search) {
      throw new TypeError("Set PAXARC_COMPATIBLE_URL to trusted HTTPS without query parameters");
    }
    return new ChatModel(url, name, {token:process.env.PAXARC_COMPATIBLE_KEY, maxTokens});
  }
  return new HostedReviewer(provider, name, maxTokens,
    provider === "openai" ? process.env.OPENAI_API_KEY : process.env.ANTHROPIC_API_KEY);
}

// The trusted predictor sees the fields permitted for this stage. Register the
// model as remote when the predictor sends data to any other process.
export class ScoredModel {
  #predict;
  constructor(predict, { threshold = 0.85 } = {}) {
    if (typeof predict !== "function" || !Number.isFinite(threshold) || threshold <= 0.5 || threshold > 1) {
      throw new TypeError("Provide a local predictor and a threshold above 0.5 and at most 1");
    }
    this.#predict = predict;
    this.threshold = threshold;
    Object.freeze(this);
  }

  async analyze(signals, prompt, signal) {
    const probability = await this.#predict(signals, signal);
    if (!Number.isFinite(probability) || probability < 0 || probability > 1) {
      throw new RangeError("Invalid probability");
    }
    if (probability >= this.threshold) return "suspicious";
    return 1 - probability >= this.threshold ? "normal" : "uncertain";
  }
}

// One instance is one reservation pool, shared across calls to a pipeline.
// Reserve synchronously before dispatch. Failures, timeouts and aborts count.
export class Budgeted {
  #reviewer;
  #used = 0;

  constructor(reviewer, {calls, costPerCall = 0, budget = 0}) {
    if (typeof reviewer?.analyze !== "function" ||
        (reviewer.remoteRequired !== undefined && typeof reviewer.remoteRequired !== "boolean")) {
      throw new TypeError("Expected a review model");
    }
    if (!Number.isSafeInteger(calls) || calls < 0 || calls > 100000 ||
        ![budget, costPerCall].every(n=>Number.isSafeInteger(n) && n>=0 && n<=1e9) ||
        Boolean(budget)!==Boolean(costPerCall)) {
      throw new RangeError("Set a call limit and, optionally, a budget and cost per call in whole units");
    }
    this.#reviewer = reviewer;
    this.remoteRequired = reviewer.remoteRequired === true;
    this.calls = calls;
    this.costPerCall = costPerCall;
    this.budget = budget;
    Object.freeze(this);
  }

  get used() { return this.#used; }

  async analyze(signals, prompt, signal) {
    if (this.#used >= this.calls || (this.#used+1)*this.costPerCall > this.budget) {
      throw new Error("Review budget exhausted");
    }
    if (!this.remoteRequired && this.#reviewer.remoteRequired) throw new Error("Destination changed");
    this.#used++;
    return this.#reviewer.analyze(signals,prompt,signal);
  }
}
