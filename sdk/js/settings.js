// Shared on-disk format with paxarc.settings.Settings. Environment overrides
// cannot authorize a hosted model. Only the explicit file setting can.
import { lstatSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { Budgeted, createReviewer } from "./models.js";
import { Pipeline } from "./pipeline.js";

const profiles = {
  "ai-application":[30,4], "api-service":[300,8], "cpu-light":[90,5],
  "fastapi-saas":[100,4], hybrid:[120,5], "local-fast":[120,5],
  "local-reasoning":[80,4], "rules-only":[120,5],
};
const defaults = {
  mode:"monitor", profile:"rules-only", provider:"statistics", model:null, local_only:true,
  max_tokens:256, calls:10, timeout:8, budget:0, cost_per_call:0,
};
const providers = ["statistics","ollama","openai","anthropic","compatible","gemini","jev"];

function validate(data) {
  if (!data || Object.getPrototypeOf(data)!==Object.prototype ||
      Object.keys(data).some(key=>!Object.hasOwn(defaults,key))) {
    throw new TypeError("Unexpected settings field");
  }
  const settings = {...defaults,...data};
  const {mode,profile,provider,model,local_only,timeout,cost_per_call,budget}=settings;
  if (!["monitor","alert","protect"].includes(mode) || !providers.includes(provider) ||
      typeof profile!=="string" || !Object.hasOwn(profiles,profile)) {
    throw new TypeError("Unknown mode, profile or provider");
  }
  if (typeof local_only!=="boolean" || (local_only && !["statistics","ollama"].includes(provider))) {
    throw new TypeError("Hosted review requires local_only: false");
  }
  if (model!==null && (typeof model!=="string" || !model.trim() || model.length>200)) {
    throw new TypeError("Invalid model ID");
  }
  if (!Number.isFinite(timeout) || timeout<=0 || timeout>60 || Boolean(budget)!==Boolean(cost_per_call)) {
    throw new RangeError("Invalid timeout or cost limits");
  }
  for (const [field,min,max] of [["max_tokens",1,4096],["calls",0,100000],["budget",0,1e9],["cost_per_call",0,1e9]]) {
    const value=settings[field];
    if (!Number.isInteger(value) || value<min || value>max) throw new RangeError("Invalid "+field);
  }
  return Object.freeze(settings);
}

export function loadSettings(directory=process.env.PAXARC_HOME || ".paxarc") {
  const path=join(directory,"settings.json");
  const stat=lstatSync(path);
  if (!stat.isFile() || stat.size>8192) throw new TypeError("Expected a regular settings.json under 8 KiB");
  const data=JSON.parse(readFileSync(path,"utf8"));
  for (const field of ["mode","model","provider"]) {
    const value=process.env["PAXARC_"+field.toUpperCase()];
    if (value) data[field]=value;
  }
  return validate(data);
}

export function guardOptions(settings) {
  const {mode,profile}=validate(settings);
  const [limit,failures]=profiles[profile];
  return {mode,limit,failures,window:60};
}

export function createPipeline(settings) {
  const {provider,local_only,model,max_tokens,calls,budget,cost_per_call,timeout}=validate(settings);
  const fixed=["statistics","jev","gemini"].includes(provider);
  const reviewer=createReviewer({
    provider,localOnly:local_only,...(fixed?{}:{model:model??undefined,maxTokens:max_tokens}),
  });
  const stage={
    layer:provider==="statistics"?"1":fixed?"1.5":"2", source:provider,
    model:new Budgeted(reviewer,{calls,budget,costPerCall:cost_per_call}),
    destination:provider==="statistics"?"local":"remote",
    prompt:"Classify the supplied web request counts for operator review. Use uncertain when context is insufficient. Never grant access or propose an action.",
  };
  return new Pipeline([stage],{timeout,maxCalls:1});
}
