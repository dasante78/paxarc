// Opt-in local state for Node 22.13+. Keep node:sqlite out of the core imports.
import { DatabaseSync } from "node:sqlite";
import { createHmac, randomBytes } from "node:crypto";
import { closeSync, lstatSync, mkdirSync, openSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { parseFinding } from "./contracts.js";

function positive(n, max = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(n) || n < 1 || n > max) throw new RangeError("Invalid integer or out of bounds");
  return n;
}

function operationName(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(value)) {
    throw new TypeError("Provide a stable, non-sensitive operation name");
  }
  return value;
}

function privateFile(path) {
  if (typeof path !== "string" || !path || path === ":memory:") {
    throw new TypeError("Supply a database path in a private directory");
  }
  const file = resolve(path);
  const dir = dirname(file);
  mkdirSync(dir, { recursive:true, mode:0o700 });
  const verify = (stat, mask) => {
    if (!process.getuid || stat.uid !== process.getuid() || (stat.mode & mask)) {
      throw new Error("Use an owner-only directory (0700) and database (0600) on a POSIX filesystem");
    }
  };
  const parent = lstatSync(dir);
  if (!parent.isDirectory()) throw new Error("Expected a private directory");
  verify(parent, 0o077);
  try { closeSync(openSync(file, "wx", 0o600)); }
  catch (e) { if (e.code !== "EEXIST") throw e; }
  const stat = lstatSync(file);
  if (!stat.isFile() || stat.nlink !== 1) throw new Error("Expected an ordinary, unlinked database file");
  verify(stat, 0o177);
  return file;
}

const schema = `
  CREATE TABLE IF NOT EXISTS paxarc_node_v1 (
    id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL, secret BLOB NOT NULL,
    version INTEGER NOT NULL
  );
  CREATE TABLE IF NOT EXISTS storage (
    id INTEGER PRIMARY KEY CHECK(id=1), maxMb INTEGER NOT NULL
  );
  INSERT OR IGNORE INTO storage VALUES(1,512);
  CREATE TABLE IF NOT EXISTS temporary_caps (incidentId INTEGER PRIMARY KEY, cap INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS windows (
    scope TEXT, start INTEGER, requests INTEGER, successes INTEGER,
    PRIMARY KEY(scope,start)
  );
  CREATE INDEX IF NOT EXISTS by_start ON windows(start);
  CREATE TABLE IF NOT EXISTS limits (
    operation TEXT, scope TEXT, cap INTEGER, version INTEGER,
    PRIMARY KEY(operation,scope)
  );
  CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, operation TEXT, start INTEGER,
    reason TEXT, state TEXT, count INTEGER, baseline REAL, eventId INTEGER, created INTEGER, expires INTEGER,
    version INTEGER, UNIQUE(scope,start)
  );
  CREATE UNIQUE INDEX IF NOT EXISTS one_hold ON incidents(scope) WHERE state='active';
  CREATE INDEX IF NOT EXISTS by_age ON incidents(created);
  CREATE INDEX IF NOT EXISTS by_expiry ON incidents(state,expires);
  CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, operation TEXT, start INTEGER,
    timestamp INTEGER, status INTEGER, requests INTEGER, failures INTEGER, reason TEXT,
    action TEXT, retry INTEGER, window INTEGER, version INTEGER
  );
  CREATE INDEX IF NOT EXISTS by_timestamp ON events(timestamp);
  CREATE INDEX IF NOT EXISTS by_scope ON events(scope,timestamp);
  CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, version INTEGER, timestamp INTEGER, action TEXT, incidentId INTEGER,
    scope TEXT, operation TEXT, cap INTEGER, previousCap INTEGER
  );
  CREATE INDEX IF NOT EXISTS audit_time ON audit(timestamp);
`;

export class Defense {
  #db;
  #key;
  #clock;
  #settings;

  constructor(path, options = {}) {
    const {
      mode="approval", threshold=10, window=60, ttl=120, retention=86400,
      clock=()=>Date.now()/1000,
    } = options;
    if (Object.keys(options).some(k=>!["mode","threshold","window","ttl","retention","clock"].includes(k)) ||
        !["observe","approval","auto"].includes(mode) || typeof clock !== "function") {
      throw new TypeError("Invalid defense settings");
    }
    positive(threshold, 100000);
    positive(window, 3600);
    positive(ttl, 3600);
    positive(retention, 30*86400);
    if (retention < Math.max(window, ttl)) throw new RangeError("Retention must cover the window and TTL");
    this.#clock = clock;
    this.#settings = Object.freeze({mode, threshold, window, ttl, retention});
    const config = JSON.stringify(this.#settings);
    this.#db = new DatabaseSync(privateFile(path));
    try {
      this.#db.exec("PRAGMA busy_timeout=250; PRAGMA trusted_schema=OFF; PRAGMA secure_delete=ON;");
      this.#write(() => {
        if (this.#one("SELECT count(*) n FROM sqlite_master WHERE type='table'").n &&
            !this.#one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paxarc_node_v1'")) {
          throw new Error("Use a dedicated Node defense database");
        }
        const revision=this.#one("PRAGMA user_version").user_version;
        if(revision!==0 && revision!==1) throw new Error("Upgrade the SDK to read this store");
        this.#db.exec(schema);
        if(!revision) this.#db.exec("PRAGMA user_version=1");
        const meta = this.#one("SELECT config,secret FROM paxarc_node_v1 WHERE id=1");
        if (meta && meta.config !== config) throw new Error("All workers must use the original defense settings");
        this.#key = meta?.secret ?? randomBytes(32);
        if (!meta) this.#run("INSERT INTO paxarc_node_v1 VALUES(1,?,?,0)", config, this.#key);
      }, false);
    } catch (error) {
      this.#db.close();
      throw error;
    }
    Object.freeze(this);
  }

  close() { this.#db.close(); }

  #run(sql,...args) { return this.#db.prepare(sql).run(...args); }
  #one(sql,...args) { return this.#db.prepare(sql).get(...args); }
  #rows(sql,...args) { return this.#db.prepare(sql).all(...args).map(r=>({...r})); }

  #write(fn, maintain=true) {
    const now = Math.floor(this.#clock());
    this.#db.exec("BEGIN IMMEDIATE");
    try {
      if (!Number.isSafeInteger(now) || now < 0) throw new TypeError("Expected epoch seconds");
      if (maintain) {
        const maxMb=positive(this.#one("SELECT maxMb FROM storage").maxMb,65536);
        const pageSize=positive(this.#one("PRAGMA page_size").page_size);
        this.#db.exec("PRAGMA max_page_count="+Math.floor(maxMb*1048576/pageSize));
        this.#maintain(now);
      }
      const result = fn(now);
      this.#db.exec("COMMIT");
      return result;
    } catch (error) {
      if (this.#db.isTransaction!==false) { try {this.#db.exec("ROLLBACK");} catch { /* SQLite can roll back automatically on disk failure. */ } }
      throw error;
    }
  }

  #version(expected) {
    const {version} = this.#one("SELECT version FROM paxarc_node_v1");
    if (expected !== undefined && version !== expected) throw new Error("Policy changed. Preview again");
    return version;
  }

  #log(now, action, {id=null,scope,operation,cap=null,previousCap=null}, changed=false) {
    if (changed) this.#run("UPDATE paxarc_node_v1 SET version=version+1");
    const version = this.#version();
    this.#run("INSERT INTO audit VALUES(NULL,?,?,?,?,?,?,?,?)",
      version, now, action, id, scope, operation, cap, previousCap);
    return version;
  }

  #maintain(now) {
    for (const row of this.#rows("SELECT * FROM incidents WHERE state IN ('active','pending') AND expires<=?",now)) {
      const cap=this.#one("SELECT cap FROM temporary_caps WHERE incidentId=?",row.id)?.cap;
      const version = this.#log(now,"expired",{...row,cap},row.state==="active");
      this.#run("UPDATE incidents SET state='expired',version=? WHERE id=?",version,row.id);
    }
    const cutoff = now - this.#settings.retention;
    this.#run("DELETE FROM events WHERE timestamp<=?", cutoff);
    this.#run("DELETE FROM windows WHERE start<=?", cutoff);
    this.#run("DELETE FROM incidents WHERE created<=? AND state!='active'", cutoff);
    this.#run("DELETE FROM audit WHERE timestamp<=?", cutoff);
    this.#run("DELETE FROM temporary_caps WHERE NOT EXISTS (SELECT 1 FROM incidents WHERE id=incidentId)");
  }

  #scope({tenant,actor,operation}, kind="actor") {
    operationName(operation);
    for (const id of [tenant,actor]) {
      if (typeof id !== "string" || !id.trim() || Buffer.byteLength(id)>256) {
        throw new TypeError("Provide a verified tenant and actor");
      }
    }
    return createHmac("sha256",this.#key).update(JSON.stringify([kind,tenant,actor,operation])).digest("hex");
  }

  #team(tenant,operation) {
    return "team:" + this.#scope({tenant,actor:"aggregate",operation},"tenant");
  }

  #count(scope,now) {
    const current = this.#one("SELECT start FROM windows WHERE scope=? AND start>? ORDER BY start DESC LIMIT 1",
      scope,now-this.#settings.window);
    const start = current?.start ?? now;
    return this.#one(`INSERT INTO windows VALUES(?,?,1,0)
      ON CONFLICT(scope,start) DO UPDATE SET requests=requests+1 RETURNING start,requests`,scope,start);
  }

  // One read/write transaction per scoped decision. No user callback or model runs under the lock.
  begin(identity, enforce) {
    if (!identity || typeof enforce!=="boolean" ||
        Object.keys(identity).sort().join(",")!=="actor,operation,tenant") {
      throw new TypeError("Provide a scope with tenant, actor and operation");
    }
    const {tenant,actor,operation} = identity;
    const scope = this.#scope({tenant,actor,operation});
    const team = this.#team(tenant,operation);
    const {window} = this.#settings;
    const ticket = this.#write(now => {
      const {start,requests} = this.#count(scope,now);
      const aggregate = this.#count(team,now);
      const tenantCap = this.#one("SELECT cap FROM limits WHERE operation=? AND scope=?",operation,team);
      const {cap} = this.#one("SELECT min(cap) cap FROM limits WHERE operation=? AND scope IN ('',?)",operation,scope);
      const active=this.#one(`SELECT expires,cap FROM incidents LEFT JOIN temporary_caps
        ON id=incidentId WHERE scope=? AND state='active'`,scope);
      const {version} = this.#one("SELECT version FROM paxarc_node_v1");
      let reason = "normal", retry = 0;
      if (active && active.cap===null) {
        reason = "adaptive_block";
        retry = active.expires-now;
      } else if (tenantCap && aggregate.requests > tenantCap.cap) {
        reason = "tenant_limit";
        retry = aggregate.start + window - now;
      } else if (cap !== null && requests > cap) {
        reason = "operation_limit";
        retry = start + window - now;
      } else if (active && requests>active.cap) {
        reason="operation_limit";
        retry=Math.min(start+window,active.expires)-now;
      }
      return {scope,operation,start,requests,reason,retry,version,enforce};
    });
    let used = false;
    return {
      reason:ticket.reason, retry:ticket.retry,
      record:(event,guardWindow)=>{
        if (used) throw new Error("Already recorded");
        used = true;
        return this.#record(ticket,event,guardWindow);
      },
    };
  }

  #record(ticket,event,guardWindow) {
    const {scope,operation,start,version,enforce} = ticket;
    const {status,requests,failures,action,reason,retry} = event;
    return this.#write(now=>{
      const id = this.#run(`INSERT INTO events
        (scope,operation,start,timestamp,status,requests,failures,reason,action,retry,window,version)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)`,
        scope,operation,start,now,status,requests,failures,reason,action,retry,guardWindow,version).lastInsertRowid;
      if (status<200 || status>=300 || action==="block" || now>=start+this.#settings.window) return id;
      const row = this.#one("UPDATE windows SET successes=successes+1 WHERE scope=? AND start=? RETURNING successes",scope,start);
      if (!row) return id;
      const count = row.successes;
      const existing = this.#one("UPDATE incidents SET count=? WHERE scope=? AND start=? RETURNING *",count,scope,start);
      const volume = count>=this.#settings.threshold;
      const auto = enforce && volume && this.#settings.mode==="auto";
      if (existing) {
        // An early advisory finding cannot suppress an explicit volume rule.
        // Preserve any earlier operator decision, rollback or expiry.
        if (auto && existing.state==="pending" &&
            !this.#one("SELECT 1 FROM incidents WHERE scope=? AND state='active'",scope)) {
          const nextVersion = this.#log(now,"auto",existing,true);
          this.#run(`UPDATE incidents SET state='active',reason='volume',eventId=?,created=?,expires=?,version=?
            WHERE id=?`,id,now,now+this.#settings.ttl,nextVersion,existing.id);
        }
        return id;
      }
      const history = this.#one(`SELECT count(*) n,avg(successes) mean FROM (
        SELECT successes FROM windows WHERE scope=? AND start<? ORDER BY start DESC LIMIT 10)`,scope,start);
      if (volume) {
        this.#propose(now,ticket,id,"volume",count,history.mean,auto);
      } else if (history.n>=3 && count>=3 && count>3*history.mean) {
        this.#propose(now,ticket,id,"baseline",count,history.mean,false);
      }
      return id;
    });
  }

  #propose(now,{scope,operation,start,timestamp=now},eventId,reason,count,baseline,activate) {
    const current = this.#one("SELECT * FROM incidents WHERE scope=? AND (start=? OR state='active')",scope,start);
    if (current) return {...current};
    const state = activate ? "active" : this.#settings.mode==="observe" ? "observed" : "pending";
    const expires = activate ? now+this.#settings.ttl : timestamp+Math.min(this.#settings.retention,3600);
    const id = this.#run(`INSERT INTO incidents
        (scope,operation,start,reason,state,count,baseline,eventId,created,expires,version)
        VALUES(?,?,?,?,?,?,?,?,?,?,0)`,
      scope,operation,start,reason,state,count,baseline,eventId,now,expires).lastInsertRowid;
    const version = this.#log(now,activate ? "auto" : state,{id,scope,operation},activate);
    this.#run("UPDATE incidents SET version=? WHERE id=?",version,id);
    return this.#incident(id);
  }

  #incident(id) {
    const row = this.#one("SELECT * FROM incidents WHERE id=?",positive(id));
    if (!row) throw new RangeError("Unknown incident");
    return {...row};
  }

  recommend(eventId, findings) {
    positive(eventId);
    if (!Array.isArray(findings)) throw new TypeError("Expected pipeline findings");
    if (!Array.from(findings,parseFinding).some(f=>f.layer!=="0" && f.label==="suspicious")) return null;
    return this.#write(now=>{
      const event = this.#one("SELECT * FROM events WHERE id=? AND timestamp>?",eventId,now-this.#settings.retention);
      if (!event) throw new RangeError("Unknown or expired event");
      if (event.action==="block" || now-event.timestamp>=Math.min(this.#settings.retention,3600)) return null;
      const {count} = this.#one(`SELECT count(*) count FROM events WHERE scope=? AND start=?
        AND status BETWEEN 200 AND 299`,event.scope,event.start);
      return this.#propose(now,event,eventId,"review",count,null,false);
    });
  }

  #transition(id, expected, next, options={}) {
    if (Object.getPrototypeOf(options)!==Object.prototype ||
        Object.keys(options).some(key=>key!=="expectedVersion" && !(key==="cap" && next==="active"))) {
      throw new TypeError("Unexpected transition options");
    }
    const {expectedVersion} = options;
    return this.#write(now=>{
      const row = this.#incident(id);
      this.#version(expectedVersion);
      if (row.state!==expected) throw new Error("Incident is not " + expected);
      if (next==="active" && this.#one("SELECT 1 FROM incidents WHERE scope=? AND state='active'",row.scope)) {
        throw new Error("Scope already has an active restriction");
      }
      if(next==="active" && options.cap!==undefined) {
        this.#run("INSERT INTO temporary_caps VALUES(?,?)",id,positive(options.cap,100000));
      }
      const cap=this.#one("SELECT cap FROM temporary_caps WHERE incidentId=?",id)?.cap;
      const version=this.#log(now,next,{...row,cap},next==="active" || row.state==="active");
      const expires = next==="active" ? now + this.#settings.ttl : now;
      this.#run("UPDATE incidents SET state=?,version=?,expires=? WHERE id=?",next,version,expires,id);
      return this.#incident(id);
    });
  }

  approve(id, options) { return this.#transition(id,"pending","active",options); }
  reject(id, options) { return this.#transition(id,"pending","rejected",options); }
  rollback(id, options) { return this.#transition(id,"active","rolled_back",options); }

  preview(id, options={}) {
    if(Object.keys(options).some(k=>k!=="cap")) throw new TypeError("Unexpected preview option");
    return this.#write(now=>{
      const row=this.#incident(id);
      const cap=this.#one("SELECT cap FROM temporary_caps WHERE incidentId=?",id)?.cap ??
        (options.cap===undefined ? null : positive(options.cap,100000));
      const counts=this.#one(`WITH replay AS (
        SELECT status,action,row_number() OVER(PARTITION BY start ORDER BY id) AS attempt
        FROM events WHERE scope=? AND timestamp>?)
        SELECT count(*) AS events,
          count(*) FILTER (WHERE action!='block' AND attempt>?) AS wouldBlock,
          count(*) FILTER (WHERE status BETWEEN 200 AND 299 AND attempt>?) AS successful
        FROM replay`,row.scope,now-this.#settings.retention,cap??0,cap??0);
      const outcomes=this.#one(`SELECT count(*) AS observed,
        count(*) FILTER (WHERE action='block' AND reason IN ('operation_limit','adaptive_block')) AS stopped,
        count(*) FILTER (WHERE status BETWEEN 200 AND 299) AS served FROM events WHERE scope=?
        AND version >= (SELECT version FROM audit WHERE incidentId=? AND action IN ('active','auto')
          ORDER BY id DESC LIMIT 1) AND timestamp<?`,row.scope,id,row.expires);
      return {...row,...counts,cap,outcomes:{...outcomes},ttl:this.#settings.ttl,currentVersion:this.#version()};
    });
  }

  undoLimit(historyId,{expectedVersion}={}) {
    if(!Number.isSafeInteger(expectedVersion)) throw new TypeError("Supply the current policy version");
    return this.#write(now=>{
      this.#version(expectedVersion);
      const row=this.#one("SELECT * FROM audit WHERE id=? AND action='limit'",positive(historyId));
      if(!row) throw new RangeError("Unknown limit edit");
      const {scope,operation,previousCap:cap}=row;
      if(this.#one("SELECT 1 FROM audit WHERE id>? AND operation=? AND scope=? AND action='limit'",
        historyId,operation,scope)) throw new Error("A later edit superseded this limit");
      const version=this.#log(now,"limit",{operation,scope,cap,previousCap:row.cap},row.cap!==cap);
      if(cap===null) this.#run("DELETE FROM limits WHERE operation=? AND scope=?",operation,scope);
      else this.#run("INSERT OR REPLACE INTO limits VALUES(?,?,?,?)",operation,scope,cap,version);
      return {restored:cap,version,operation};
    });
  }

  storage(maxMb) {
    return this.#write(()=>{
      const bytes=this.#one("PRAGMA page_count").page_count*this.#one("PRAGMA page_size").page_size;
      if(maxMb!==undefined) {
        if(positive(maxMb,65536)*1048576<bytes) throw new RangeError("Ceiling below current store size");
        this.#run("UPDATE storage SET maxMb=?",maxMb);
      }
      return {bytes,maxMb:this.#one("SELECT maxMb FROM storage").maxMb,schema:1};
    });
  }

  setLimit(operation, limit, options={}) {
    operationName(operation);
    if (limit!==null) positive(limit,100000);
    if (Object.getPrototypeOf(options)!==Object.prototype ||
        Object.keys(options).some(key=>!["tenant","actor","expectedVersion"].includes(key))) {
      throw new TypeError("Unexpected limit options");
    }
    const {tenant,actor,expectedVersion} = options;
    const scope = actor!==undefined ? this.#scope({tenant,actor,operation}) :
      tenant!==undefined ? this.#team(tenant,operation) : "";
    return this.#write(now=>{
      this.#version(expectedVersion);
      const previousCap = this.#one("SELECT cap FROM limits WHERE operation=? AND scope=?",operation,scope)?.cap ?? null;
      const version = this.#log(now,"limit",{scope,operation,cap:limit,previousCap},previousCap!==limit);
      if (limit===null) this.#run("DELETE FROM limits WHERE scope=? AND operation=?",scope,operation);
      else this.#run("INSERT OR REPLACE INTO limits VALUES(?,?,?,?)",operation,scope,limit,version);
      return {operation,scope,cap:limit,version};
    });
  }

  status() {
    return this.#write(()=>({
      ...this.#settings,...this.#one("SELECT version FROM paxarc_node_v1"),
      ...this.#one(`SELECT count(*) incidents,(SELECT count(*) FROM events) events, count(*) FILTER (WHERE state='pending') pending,
        count(*) FILTER (WHERE state='active') active FROM incidents`),
    }));
  }
  incidents(limit=100) {
    return this.#write(()=>this.#rows("SELECT * FROM incidents ORDER BY id DESC LIMIT ?",positive(limit,1000)));
  }
  events(limit=100) {
    return this.#write(now=>this.#rows("SELECT * FROM events WHERE timestamp>? ORDER BY id DESC LIMIT ?",
      now-this.#settings.retention,positive(limit,1000)));
  }
  history(limit=100) {
    return this.#write(now=>this.#rows("SELECT * FROM audit WHERE timestamp>? ORDER BY id DESC LIMIT ?",
      now-this.#settings.retention,positive(limit,1000)));
  }
  rules() { return this.#write(()=>this.#rows("SELECT * FROM limits ORDER BY version DESC")); }
}
