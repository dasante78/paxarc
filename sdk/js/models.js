// Network adapters are explicitly remote, including loopback models.
const labels = ["normal", "suspicious", "uncertain"];
const maxBytes = 65536;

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
  constructor(endpoint, model, { ollama = false, token } = {}) {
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
    Object.freeze(this);
  }
  async analyze(signals, prompt, signal) {
    const messages = [
      {role:"system",content:prompt+' Return only JSON with one key "label" set to normal, suspicious or uncertain.'},
      {role:"user",content:JSON.stringify(signals)}
    ];
    const options = this.ollama ? {
      format:{type:"object",properties:{label:{type:"string",enum:labels}},required:["label"],additionalProperties:false},
      options:{num_predict:128,temperature:0,seed:27}
    } : {response_format:{type:"json_object"},max_tokens:512};
    const headers = this.#token ? {authorization:"Bearer "+this.#token} : {};
    const data = await post(this.endpoint, {model:this.model, messages, stream:false,...options},headers,signal);
    const result = JSON.parse((this.ollama ? data : data.choices[0]).message.content);
    if (Object.keys(result).length !== 1 || !labels.includes(result.label)) throw new Error("Invalid model label");
    return result.label;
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
