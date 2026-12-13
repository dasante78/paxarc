import { performance } from "node:perf_hooks";
import { SignalSchema } from "./contracts.js";
import { ChatModel, createReviewer } from "./models.js";
import { Behavior } from "./behavior.js";

const actions=["allow","flag","block","throttle"];
const prompt="Classify only the supplied pre-response web request measurements. Choose uncertain when there is insufficient evidence. Do not authorize access.";
const isModel = value=>typeof value?.analyze==="function" &&
  (value.remoteRequired===undefined || typeof value.remoteRequired==="boolean");

export class Live {
  #models;
  #active=0;
  #used=0;
  #volume;
  #learn;
  #cost;
  #behavior;
  #remote;
  #schema;
  #values;
  #history=[];

  constructor(model, options={}) {
    const {action="flag",shadow=true,fallback="flag",timeout=0.2,retry=30,
      calls=100,concurrency=4,budget=0,costPerCall=0,escalate,
      behavior,learn=()=>true,volume=()=>0,shareBehavior=false,localOnly=true,schema,values}=options;
    const allowed=["action","shadow","fallback","timeout","retry","calls","concurrency","budget",
      "costPerCall","escalate","behavior","learn","volume","shareBehavior","localOnly","schema","values"];
    if(Object.keys(options).some(key=>!allowed.includes(key)) || !actions.includes(action) ||
        !actions.includes(fallback) || typeof shadow!=="boolean" || typeof shareBehavior!=="boolean" ||
        typeof localOnly!=="boolean" || (model!==null && !isModel(model)) ||
        (model===null && (!behavior || escalate!==undefined)) ||
        (escalate!==undefined && !isModel(escalate)) ||
        ((schema!==undefined || values!==undefined) && (!(schema instanceof SignalSchema) || typeof values!=="function")) ||
        (behavior!==undefined && !(behavior instanceof Behavior)) || typeof volume!=="function" ||
        typeof learn!=="function" || ((options.volume!==undefined || options.learn!==undefined) && !behavior)) {
      throw new TypeError("Invalid live reviewer or settings");
    }
    const int=(v,min,max)=>Number.isSafeInteger(v)&&v>=min&&v<=max;
    if(!int(calls,0,100000) || !int(concurrency,1,128) || !int(retry,1,3600) ||
       !Number.isFinite(timeout) || timeout<0.001 || timeout>60 ||
       !int(budget,0,1e9) || !int(costPerCall,0,1e9) || Boolean(budget)!==Boolean(costPerCall)) {
      throw new RangeError("Invalid live limits or cost allowance");
    }
    this.#schema=schema;
    this.#values=values;
    this.#models=model===null?[]:escalate?[model,escalate]:[model];
    if(localOnly) for(const m of this.#models) {
      if(m.remoteRequired && !(m instanceof ChatModel && m.ollama &&
        ["127.0.0.1","[::1]"].includes(new URL(m.endpoint).hostname) && !/[-:]cloud/i.test(m.model))) {
        throw new TypeError("Hosted live checks require localOnly: false");
      }
    }
    this.#remote=this.#models.map(m=>m.remoteRequired===true);
    this.#volume=volume;
    this.#learn=learn;
    this.#behavior=behavior;
    this.#cost=costPerCall;
    Object.assign(this,{action,shadow,fallback,timeout,retry,calls,concurrency,budget,shareBehavior});
    Object.freeze(this);
  }

  get used() { return this.#used; }
  get active() { return this.#active; }
  get decisions() { return this.#history.slice(); }

  async #invoke(index,base,behavior,extra,deadline,trace) {
    const missing=code=>{ trace.failure=code;return "unavailable"; };
    if(this.#used>=this.calls || (this.#used+1)*this.#cost>this.budget) return missing("budget");
    if(this.#active>=this.concurrency) return missing("busy");
    if(performance.now()>=deadline) return missing("timeout");
    const reviewer=this.#models[index];
    const remote=this.#remote[index];
    if(!remote && reviewer.remoteRequired) return missing("destination");
    const input=Object.freeze({...base,...this.#schema?.project(extra,remote?"remote":"local"),
      ...((!remote || this.shareBehavior)?behavior:null)});
    this.#used++;
    this.#active++;
    const controller=new AbortController();
    const work=Promise.resolve().then(async ()=>{
      try {
        const label=await reviewer.analyze(input,prompt,controller.signal);
        return ["normal","uncertain","suspicious"].includes(label)?label:missing("invalid");
      } catch {
        return missing("provider");
      } finally {
        // A non-cooperative model still occupies its slot until settlement.
        this.#active--;
      }
    });
    let timer;
    try {
      const expiration=new Promise(resolve=>{
        timer=setTimeout(()=>{resolve(missing("timeout")); controller.abort();},Math.max(1,deadline-performance.now()));
      });
      const result=await Promise.race([work,expiration]);
      return performance.now()>=deadline ? missing("timeout") : result;
    } finally {
      clearTimeout(timer);
    }
  }

  async decide(request,identity,base) {
    const start=performance.now();
    const deadline=start+this.timeout*1000;
    const trace={failure:null}, labels=[];
    let context,learn=false;
    try {
      if(this.#behavior) {
        const volume=this.#volume(request);
        if(typeof volume?.then==="function") {
          Promise.resolve(volume).catch(()=>{});
          throw new TypeError("Volume must be synchronous");
        }
        learn=this.#learn(request);
        if(typeof learn!=="boolean") {
          if(typeof learn?.then==="function") Promise.resolve(learn).catch(()=>{});
          throw new TypeError("Learning hook must return a boolean");
        }
        context=this.#behavior.assess(identity,volume,base.window);
      }
      const values=this.#values?.(request);
      if(typeof values?.then==="function") {
        Promise.resolve(values).catch(()=>{});
        throw new TypeError("The values hook must be synchronous");
      }
      const extra=this.#schema?.validate(values);
      if(context && extra && Object.keys(extra).some(k=>Object.hasOwn(context.signals,k))) {
        throw new TypeError("Conflicting behavior fields");
      }
      if(!this.#models.length) {
        labels.push(context.signals.risk>=this.#behavior.threshold?"suspicious":"normal");
      } else for(let i=0;i<this.#models.length;i++) {
        labels.push(await this.#invoke(i,base,context?.signals,extra,deadline,trace));
        if(labels.at(-1)!=="uncertain") break;
      }
    } catch {
      labels.push("unavailable");
      trace.failure="context";
    }
    const label=labels.at(-1);
    const proposed=label==="normal"?"allow":label==="suspicious"?this.action:this.fallback;
    const reason=proposed==="allow" ? "normal" :
      (this.shadow || proposed==="flag") && label!=="suspicious" ? "live_unavailable" :
      this.shadow ? "live_shadow" : "live_"+proposed;
    const retry=reason==="live_throttle"?this.retry:0;
    const evidence=Object.keys(context?.signals ?? {}).filter(k=>k.startsWith("unusual_") && context.signals[k]);
    const result=Object.freeze({label,action:proposed,reason,shadow:this.shadow,labels:Object.freeze(labels),
      elapsedMs:Math.ceil(performance.now()-start),risk:context?.signals.risk ?? null,
      evidence:Object.freeze(evidence),failure:trace.failure});
    if(this.#history.length===1000) this.#history.shift();
    this.#history.push(result);
    return {reason,retry,result,record:status=>context?.record(status,label,learn)};
  }
}

export function liveProvider(ai,{model,localOnly=true,maxTokens=256,...settings}={}) {
  if(ai==="behavior") {
    const behavior=settings.behavior ?? new Behavior();
    return new Live(null,{...settings,behavior,localOnly});
  }
  const fixed=["statistics","jev","gemini"].includes(ai);
  const reviewer=createReviewer({provider:ai,localOnly,...(fixed?{}:{model,maxTokens})});
  return new Live(reviewer,{...settings,localOnly});
}

export function selectLive(live) {
  if(live===undefined) return ()=>undefined;
  if(live instanceof Live) return ()=>live;
  if(!live || Object.getPrototypeOf(live)!==Object.prototype) throw new TypeError("Expected a Live or exact path map");
  const routes=new Map(Object.entries(live));
  if(!routes.size) throw new TypeError("No live routes supplied");
  for(const [key,value] of routes) {
    if(!key.startsWith("/") || !(value instanceof Live)) throw new TypeError("Use absolute paths mapped to Live");
  }
  return path=>{
    try { return routes.get(decodeURIComponent(path)); }
    catch { return undefined; }
  };
}
