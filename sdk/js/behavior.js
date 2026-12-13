import { createHmac, randomBytes } from "node:crypto";

function median(values) {
  const sorted = values.sort((a,b) => a-b);
  return (sorted[Math.floor((sorted.length-1)/2)]+sorted[Math.floor(sorted.length/2)])/2;
}

// Retain only successful trusted observations for the reference distribution.
// Keep recent alerts separately. Neither stream stores raw IDs or URLs.
export class Behavior {
  #secret = randomBytes(32);
  #clock;
  #buckets = new Map();
  constructor({learning=20, history=128, capacity=1000, threshold=40, clock=()=>Date.now()/1000}={}) {
    if (![learning,history,capacity].every(n=>Number.isSafeInteger(n) && n>0) ||
        !Number.isInteger(threshold) || threshold<1 || threshold>100 || history>4096 || learning>history || capacity>100000 || typeof clock!=="function") {
      throw new RangeError("Expected 1 to 4096 observations, learning <= history and a bounded capacity");
    }
    this.learning=learning;
    this.history=history;
    this.capacity=capacity;
    this.threshold=threshold;
    this.#clock=clock;
    Object.freeze(this);
  }

  #key(...parts) {
    return createHmac("sha256",this.#secret).update(JSON.stringify(parts)).digest("hex");
  }

  #save(key,update) {
    const value=this.#buckets.get(key) ?? {rows:[],alerts:[]};
    update(value);
    if(value.rows.length>this.history) value.rows.shift();
    if(value.alerts.length>this.history) value.alerts.shift();
    this.#buckets.delete(key);
    if(this.#buckets.size>=this.capacity*4) this.#buckets.delete(this.#buckets.keys().next().value);
    this.#buckets.set(key,value);
  }

  assess({tenant,actor,operation}, volume, window) {
    if (![tenant,actor,operation].every(v=>typeof v==="string" && v.trim() && Buffer.byteLength(v)<=256) ||
        !Number.isSafeInteger(volume) || volume<0 || volume>1_000_000_000 ||
        !Number.isSafeInteger(window) || window<1 || window>3600) {
      throw new TypeError("Expected trusted account, tenant and operation with bounded integer volume and window");
    }
    const now = Math.floor(this.#clock());
    const date = new Date(now*1000);
    if(!Number.isFinite(date.valueOf()) || now<0) throw new TypeError("Expected valid epoch seconds");
    const hour = date.getUTCHours(), day=(date.getUTCDay()+6)%7;
    const subject = this.#key("target",tenant,actor,operation);
    const account = this.#key("actor",tenant,actor);
    const group = this.#key("tenant",tenant);
    const op = this.#key("operation",tenant,operation);
    const read = key=>this.#buckets.get(key)?.rows ?? [];
    const rows = read(subject);
    const recent = row=>row.time>now-window && row.time<=now;
    const rate = key=>1+read(key).filter(recent).length;
    const actor_rate=rate(account), operation_rate=rate(op), tenant_rate=rate(group);
    const previous=read(account).at(-1)?.operation;
    const samples=rows.length;
    const learning=samples<this.learning;
    const unusual_hour=!learning && !rows.some(row=>row.hour===hour);
    const unusual_day=!learning && !rows.some(row=>row.day===day);
    const high = (key,value)=>value>3*Math.max(1,median(rows.map(r=>r[key])));
    const unusual_volume=!learning && high("volume",volume);
    const unusual_rate=!learning && high("actor_rate",actor_rate);
    const unusual_sequence=!learning && previous!==undefined && !rows.some(r=>r.previous===previous);
    const historical_risk=(this.#buckets.get(subject)?.alerts ?? []).filter(recent).length;
    const risk=Math.min(100,20*unusual_hour+15*unusual_day+40*unusual_volume+
      30*unusual_rate+25*unusual_sequence+Math.min(20,historical_risk*5));
    const signals = Object.freeze({volume,samples,actor_rate,operation_rate,tenant_rate,risk,historical_risk,
      learning,unusual_hour,unusual_day,unusual_volume,unusual_rate,unusual_sequence});
    let used=false;
    const record=(status,label,learn=true)=>{
      if(used) return;
      used=true;
      if(label==="suspicious" || risk>=this.threshold) {
        this.#save(subject,b=>b.alerts.push({time:now}));
      } else if(learn && !(unusual_hour || unusual_day || unusual_volume || unusual_sequence || unusual_rate) &&
        label==="normal" && status>=200 && status<300) {
        this.#save(subject,b=>b.rows.push({time:now,hour,day,volume,actor_rate,previous}));
        this.#save(account,b=>b.rows.push({time:now,operation:op}));
        for(const id of [op,group]) this.#save(id,b=>b.rows.push({time:now}));
      }
    };
    return {signals,record};
  }
}
