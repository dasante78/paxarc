import {createHmac, randomBytes} from "node:crypto";
import {alerts} from "./alerts.js";

// One monitor per policy. Only report the size of completed operations.
export class VolumeMonitor {
  #count; #bytes; #notify;
  #secret = randomBytes(32);
  #recent = new Map();
  #sent = new Map();

  constructor({service, countLimit = 10, byteLimit = 50*1024*1024, webhook, extensions} = {}) {
    if (typeof service !== "string" || !/^[a-zA-Z0-9_.-]{1,80}$/.test(service))
      throw new Error("Use a short service label");
    if (!Number.isInteger(countLimit) || countLimit < 1 || countLimit > 1e6)
      throw new Error("Choose a count limit between 1 and 1,000,000");
    if (!Number.isInteger(byteLimit) || byteLimit < 1 || byteLimit > 2**50)
      throw new Error("Choose a byte limit between 1 and 2**50");
    this.#count = countLimit;
    this.#bytes = byteLimit;
    this.#notify = alerts(service, undefined, webhook, 0, false, extensions);
  }

  groupId({workspace,account} = {}) {
    if (![workspace,account].every(s => typeof s === "string" && /^[A-Za-z0-9_.:-]{1,128}$/.test(s))) return;
    return createHmac("sha256",this.#secret).update(workspace+"\0"+account).digest("hex").slice(0,32);
  }

  completed({workspace, account, bytesSent} = {}) {
    if (!Number.isInteger(bytesSent) || bytesSent < 0 || bytesSent > 2**50) return;
    const group = this.groupId({workspace,account});
    if (!group) return;
    const now = performance.now(), second = Math.floor(now/1000);
    for (const [id,at] of this.#sent) {
      if (at > now - 60000) break;
      this.#sent.delete(id);
    }
    if (this.#sent.has(group)) return;
    const bins = this.#recent.get(group) ?? new Map();
    this.#recent.delete(group);
    const current = bins.get(second) ?? [0,0];
    bins.set(second,[current[0]+1,current[1]+bytesSent]);
    let count=0, total=0;
    for (const [t,[n,b]] of bins) {
      if (t <= second-60) { bins.delete(t); continue; }
      count+=n; total+=b;
    }
    if (count >= this.#count || total >= this.#bytes) {
      if (this.#sent.size >= 60) return;
      this.#sent.set(group,now);
      try {
        this.#notify("paxarc.bulk_access",randomBytes(16).toString("hex"),{group,volume:[count,total]});
      } catch { /* A failed sink must not change the response. */ }
      return;
    }
    if (this.#recent.size >= 1024) this.#recent.delete(this.#recent.keys().next().value);
    this.#recent.set(group,bins);
  }
}
