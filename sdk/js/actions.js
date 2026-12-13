// Opt-in Node 22.13+ action checks. Only the trusted clock runs under the database lock.
import { DatabaseSync } from "node:sqlite";
import { createHmac, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { privateFile } from "./private-store.js";

const schema = readFileSync(new URL("./actions.sql", import.meta.url), "utf8");
const quantities = ["records", "bytes", "tokens", "cost"];
const metrics = ["requests", ...quantities, "unique"];
const token = () => randomBytes(32).toString("hex");
const validToken = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const deny = (status, reason) => ({allowed:false, status, reason, receipt:null});

// Copy only explicit data properties. Never inherit an authorization or cap.
function fields(value, keys) {
  if (!value || typeof value !== "object" || ![null, Object.prototype].includes(Object.getPrototypeOf(value))) {
    throw new TypeError("Expected a plain object");
  }
  const copy = Object.create(null);
  for (const key of Reflect.ownKeys(value)) {
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    if (typeof key !== "string" || (keys && !keys.includes(key)) || !Object.hasOwn(descriptor, "value")) {
      throw new TypeError("Unexpected action field");
    }
    copy[key] = descriptor.value;
  }
  return copy;
}

function number(value, min = 1, max = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < min || value > max) throw new RangeError("Invalid action quantity");
  return value;
}

function name(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(value)) {
    throw new TypeError("Expected a stable operation or group name");
  }
  return value;
}

function id(value) {
  if (typeof value !== "string" || /^ *$/.test(value) || Buffer.byteLength(value)>512 ||
      !value.isWellFormed() || /\p{Cc}/u.test(value)) throw new TypeError("Invalid trusted identifier");
  return value;
}

function limits(value) {
  const caps = fields(value, metrics);
  return metrics.map(key => Object.hasOwn(caps,key) ? number(caps[key]) : null);
}

function configure(input) {
  const policies = fields(input);
  const groups = new Map();
  const settings = [];
  for (const group of Object.keys(policies).sort()) {
    const {window, approval=false, actor={}, tenant={}} = fields(policies[group],["window","actor","tenant","approval"]);
    const actors = limits(actor), tenants = limits(tenant);
    if (typeof approval !== "boolean" || ![...actors,...tenants].some(limit => limit !== null)) {
      throw new TypeError("Each group needs at least one limit and an optional approval boolean");
    }
    settings.push([name(group), number(window,1,2592000), approval, actors, tenants]);
    const usage = quantities.filter((_,i) => actors[i+1] !== null || tenants[i+1] !== null);
    const unique = actors.at(-1) !== null || tenants.at(-1) !== null;
    groups.set(group, {window, approval, actors, tenants, usage, unique});
  }
  if (!groups.size) throw new TypeError("Provide at least one policy");
  return {groups, settings:JSON.stringify(settings)};
}

export class ActionGate {
  #db;
  #key;
  #clock;
  #groups;
  #settings;

  constructor(path, policies, options={}) {
    const {clock=()=>Math.floor(Date.now()/1000)} = fields(options,["clock"]);
    if (typeof clock !== "function") throw new TypeError("Invalid clock");
    const {groups, settings} = configure(policies);
    this.#groups = groups;
    this.#settings = settings;
    this.#clock = clock;
    this.#db = new DatabaseSync(privateFile(path));
    try {
      this.#db.exec(`PRAGMA busy_timeout=250; PRAGMA trusted_schema=OFF; PRAGMA secure_delete=ON;
        PRAGMA foreign_keys=ON; PRAGMA max_page_count=131072;`);
      this.#write(() => {
        const appId = this.#one("PRAGMA application_id").application_id;
        if (appId === 0 && !this.#one("SELECT 1 FROM sqlite_master LIMIT 1")) {
          this.#db.exec(schema);
          this.#db.exec("PRAGMA application_id=1346454321");
          this.#run("INSERT INTO action_config VALUES(1,?,?,0)", randomBytes(32), settings);
        } else if (appId !== 1346454321) {
          throw new Error("Use a dedicated action database");
        }
        const row = this.#one("SELECT secret,settings FROM action_config WHERE id=1");
        if (row?.settings !== settings || row.secret.length !== 32) throw new Error("Inconsistent action store settings");
        this.#key = row.secret;
      }, true);
    } catch (error) {
      this.#db.close();
      throw error;
    }
    Object.freeze(this);
  }

  close() { this.#db.close(); }

  #one(sql,...values) { return this.#db.prepare(sql).get(...values); }
  #run(sql,...values) { return this.#db.prepare(sql).run(...values); }
  #hash(...items) {
    return createHmac("sha256",this.#key).update(JSON.stringify(items)).digest("hex");
  }

  #write(work, init=false) {
    this.#db.exec("BEGIN IMMEDIATE");
    try {
      const time = init ? 0 : this.#clock();
      if (typeof time !== "number") throw new TypeError("Expected epoch seconds");
      const now = number(time,0,Number.MAX_SAFE_INTEGER-2592000);
      if (!init) {
        if (!this.#run(`UPDATE action_config SET last_time=?
            WHERE id=1 AND secret=? AND settings=? AND last_time<=?`,now,this.#key,this.#settings,now).changes) {
          throw new Error("Action store changed or clock moved backwards");
        }
        this.#run("DELETE FROM charges WHERE expires<=?",now);
        this.#run("DELETE FROM approvals WHERE expires<=?",now);
      }
      const result = work(now);
      this.#db.exec("COMMIT");
      return result;
    } catch (error) {
      try { this.#db.exec("ROLLBACK"); } catch { /* SQLite may already have rolled back. */ }
      throw error;
    }
  }

  #context(action) {
    const {group,tenant,actor,operation,resource="",destination="",delegate=""} =
      fields(action,["group","tenant","actor","operation","resource","destination","delegate"]);
    const policy = this.#groups.get(name(group));
    if (!policy) throw new TypeError("Unknown policy group");
    name(operation);
    id(tenant);
    id(actor);
    for (const field of [resource,destination,delegate]) if (field !== "") id(field);
    if (policy.approval && (!resource || !delegate)) throw new TypeError("Approval needs a resource and delegate");
    return {policy, account:this.#hash("actor",group,tenant,actor), team:this.#hash("tenant",group,tenant),
      tenant, fields:[group,tenant,actor,operation,resource,destination,delegate]};
  }

  #prepare(action, {usage={},resources=[]}) {
    const {policy,account,team,tenant,fields:bindingFields} = this.#context(action);
    const bound = fields(usage,policy.usage);
    const amounts = quantities.map(key => policy.usage.includes(key) ? number(bound[key]) : null);
    if (!Array.isArray(resources) || resources.length>1000 || policy.unique !== (resources.length>0)) {
      throw new TypeError("Supply up to 1000 resource IDs only when counting unique resources");
    }
    const ids = new Set();
    for (let i=0; i<resources.length; ++i) ids.add(this.#hash("resource",tenant,id(resources[i])));
    const hashes = [...ids].sort();
    return {policy, amounts, hashes, account, team,
      binding:this.#hash("binding",...bindingFields,amounts,hashes)};
  }

  approve(action, options={}) {
    const details = fields(options,["usage","resources","ttl"]);
    const {policy,binding} = this.#prepare(action,details);
    if (!policy.approval) throw new TypeError("Approval is disabled for this group");
    const ttl = number(details.ttl === undefined ? 60 : details.ttl,1,3600);
    return this.#write(now => {
      const ticket = token();
      this.#run("INSERT INTO approvals VALUES(?,?,?)",this.#hash("ticket",ticket),binding,now+ttl);
      return ticket;
    });
  }

  #totals(scope, key, limits, hashes=[]) {
    // The column name comes from the two constant callers below.
    // A tenant can have an unbounded sum across separately capped accounts.
    const columns = quantities.flatMap((metric,i)=>limits[i+1]===null ? [] : [`coalesce(sum(${metric}),0) AS ${metric}`]);
    if (limits[0]!==null) columns.unshift("count(*) AS requests");
    const totals = columns.length
      ? {...this.#one(`SELECT ${columns.join(",")} FROM charges WHERE ${scope}=?`,key)}
      : {};
    if (limits.at(-1)!==null) {
      const {n} = this.#one(`SELECT count(*) AS n FROM (
        SELECT resource FROM charges JOIN resources USING(receipt) WHERE ${scope}=?
        UNION SELECT value FROM json_each(?)
      )`,key,JSON.stringify(hashes));
      totals.unique = n;
    }
    return totals;
  }

  usage(action) {
    const {policy,account,team} = this.#context(action);
    return this.#write(() => ({
      actor:this.#totals("actor",account,policy.actors),
      tenant:this.#totals("tenant",team,policy.tenants),
    }));
  }

  #over(scope, key, limits, amounts, hashes) {
    const totals = this.#totals(scope,key,limits,hashes);
    // Distinct IDs in totals already include the proposed set.
    const additions = [1,...amounts,0];
    for (let i=0;i<metrics.length;++i) {
      if (limits[i]!==null && additions[i] > limits[i]-totals[metrics[i]]) {
        return scope+"_"+metrics[i];
      }
    }
    return null;
  }

  reserve(action, options) {
    const details = fields(options,["usage","resources","authorized","ticket"]);
    if (details.authorized === false) return deny(403,"unauthorized");
    if (details.authorized !== true) throw new TypeError("Explicit application authorization required");
    const {policy,binding,amounts,hashes,account,team} = this.#prepare(action,details);
    if (!policy.approval && Object.hasOwn(details,"ticket")) throw new TypeError("Unexpected approval ticket");
    return this.#write(now => {
      let issued;
      if (policy.approval) {
        if (!validToken(details.ticket)) return deny(403,"approval");
        issued = this.#hash("ticket",details.ticket);
        if (!this.#one("SELECT 1 FROM approvals WHERE ticket=? AND binding=?",issued,binding)) {
          return deny(403,"approval");
        }
      }
      const reason = this.#over("actor",account,policy.actors,amounts,hashes) ||
        this.#over("tenant",team,policy.tenants,amounts,hashes);
      if (reason) return deny(429,reason);
      if (issued) this.#run("DELETE FROM approvals WHERE ticket=?",issued);
      const receipt = token();
      const key = this.#hash("receipt",receipt);
      this.#run("INSERT INTO charges VALUES(?,?,?,?,?,?,?,?,0)",key,team,account,now+policy.window,...amounts);
      if (hashes.length) {
        const add = this.#db.prepare("INSERT INTO resources VALUES(?,?)");
        for (const resource of hashes) add.run(key,resource);
      }
      return {allowed:true,status:200,reason:"allowed",receipt};
    });
  }

  settle(receipt, actual) {
    if (!validToken(receipt)) return false;
    const values = fields(actual,quantities);
    const key = this.#hash("receipt",receipt);
    return this.#write(() => {
      const row = this.#one("SELECT * FROM charges WHERE receipt=? AND settled=0",key);
      if (!row) return false;
      const amounts = quantities.map(metric => {
        if (row[metric] !== null) return number(values[metric],0,row[metric]);
        if (Object.hasOwn(values,metric)) throw new TypeError("Unexpected usage");
        return null;
      });
      this.#run("UPDATE charges SET records=?,bytes=?,tokens=?,cost=?,settled=1 WHERE receipt=?",...amounts,key);
      return true;
    });
  }
}
