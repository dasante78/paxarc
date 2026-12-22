// Optional multi-worker guard. The application owns the Redis client.
import {createHmac, randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {alerts} from "./alerts.js";
import {PermissionMonitor} from "./detect.js";

const file = name => readFileSync(new URL("../../paxarc/ui/" + name, import.meta.url), "utf8");
const script = file("shared.lua"), templates = JSON.parse(file("jobs.json"));
const tables = ["policy","starts","jobs","jobs-exp","pending","pending-exp","active","active-exp","groups","groups-exp","sent","sent-exp"];
const opaque = () => randomBytes(16).toString("hex");
function validate(scope) {
  const fields = [scope?.workspace,scope?.account,scope?.client];
  if (fields.every(v => typeof v === "string" && /^[A-Za-z0-9_.:-]{1,128}$/.test(v))) return fields;
}

export class RedisGuard {
  #redis; #secret; #service; #keys; #policy; #identify; #actions; #mode; #threshold; #notify;
  #warnings = new Map();

  constructor({redis, secret, service, actions, identify, mode="observe", threshold=4, webhook, extensions} = {}) {
    if (typeof redis?.eval !== "function") throw new TypeError("Provide a connected Redis client");
    if (typeof secret !== "string" || !/^[a-f0-9]{64}$/.test(secret))
      throw new Error("Provide a private 32-byte key as lowercase hex");
    if (!["observe","enforce"].includes(mode)) throw new Error("Choose observe or enforce");
    if (typeof identify !== "function" || identify.constructor?.name === "AsyncFunction")
      throw new TypeError("Provide a synchronous server identity lookup");
    new PermissionMonitor({service,actions,threshold});
    this.#redis = redis;
    this.#secret = Buffer.from(secret, "hex");
    this.#service = service;
    this.#keys = tables.map(t => "paxarc:1:{" + service + "}:" + t);
    this.#mode = mode;
    this.#threshold = String(threshold);
    this.#policy = this.#digest("config",mode,this.#threshold,...[...actions].sort());
    this.#actions = new Set(actions);
    this.#identify = identify;
    this.#notify = alerts(service, undefined, webhook, 0, false, extensions);
  }

  #digest(...parts) {
    return createHmac("sha256",this.#secret).update([this.#service,...parts].join("\0")).digest("hex");
  }
  #identity(req) {
    try {
      const scope = this.#identify(req);
      if (scope instanceof Promise) { scope.catch(() => {}); return; }
      return validate(scope);
    } catch { return; }
  }
  groupId({workspace,account} = {}) {
    if (validate({workspace,account,client:"group"}))
      return this.#digest("group",workspace,account).slice(0,32);
  }
  #emit(...args) {
    try { this.#notify(...args); } catch { /* An unavailable sink never grants access. */ }
  }
  #warn(event) {
    const now = performance.now();
    if (now < this.#warnings.get(event)) return;
    this.#warnings.set(event,now+60000);
    this.#emit("paxarc.contain_"+event,opaque());
  }

  async #call(op, identity, action="", token="", run="") {
    const scope = identity ? this.#digest("session",...identity) : "";
    const group = identity ? this.#digest("group",...identity.slice(0,2)).slice(0,32) : "";
    const handle = token ? this.#digest("job",token) : "";
    const args = [op,this.#policy,this.#mode,this.#threshold,scope,group,action,handle,run];
    let timer;
    try {
      const timeout = new Promise((_,reject) => {timer = setTimeout(reject,1000);});
      const raw = await Promise.race([this.#redis.eval(script,{keys:this.#keys, arguments:args}), timeout]);
      const data = JSON.parse(raw);
      if (data?.ok !== true || (["release","check"].includes(op) && typeof data.active !== "boolean"))
        throw new Error("Invalid coordinator response");
      if (data.actions) this.#emit("paxarc.permission_probe",opaque(),{group,actions:data.actions});
      if (data.event) this.#emit("paxarc.contain_"+data.event,data.match);
      return data;
    } catch { this.#warn("unavailable"); }
    finally { clearTimeout(timer); }
  }

  async denied(req, action) {
    const id = this.#identity(req);
    if (id && this.#actions.has(action)) await this.#call("denied",id,action);
  }
  async blocked(req) {
    const id = this.#identity(req);
    if (!id) { this.#warn("unverified"); return this.#mode === "enforce"; }
    if (this.#mode === "observe") return false;
    const data = await this.#call("check",id);
    return data?.active !== false;
  }
  protect = async (req,res,next) => {
    if (!await this.blocked(req)) return next();
    res.writeHead(403,{"Cache-Control":"no-store"});
    res.end("Access denied");
  };
  async release(scope) {
    const id = validate(scope);
    if (!id) throw new Error("Invalid identity");
    const data = await this.#call("release",id);
    if (!data) throw new Error("Could not confirm release");
    return data.active;
  }

  async _job(req,action,notify,ref,send) {
    const id = this.#identity(req);
    let token, data;
    if (action.startsWith("stage-")) {
      token = "job_"+opaque();
      data = await this.#call("start",id,action.slice(6),token,opaque());
    } else {
      token = req.headers["x-recovery-job"];
      if (typeof token !== "string" || !/^job_[0-9a-f]{32}$/.test(token))
        return send(404,{error:"Job unavailable"});
      data = await this.#call(action,id,"",token);
    }
    if (!data) return send(503,{error:"Busy"});
    if (data.job_event) {
      try { notify("paxarc.job_"+data.job_event,data.run,{resource:data.name},ref); } catch { /* state committed */ }
    }
    const state = data.state;
    switch (state) {
      case "queued": return send(202,{state,job:token,next:"status"});
      case "packing": return send(202,{state,next:"status"});
      case "ready": return send(200,{state,next:"collect"});
      case "pending": return send(409,{error:"Job pending",next:"status"});
      case "busy": return send(429,{error:"Busy"});
      case "complete": {
        const row = templates[data.name];
        return send(200,{state,source:row.source,...row.result});
      }
      default: return send(404,{error:"Job unavailable"});
    }
  }
}
