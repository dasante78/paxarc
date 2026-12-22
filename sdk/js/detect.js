// Group explicit application denials. No request interception.
import {createHmac, randomBytes} from "node:crypto";
import {alerts} from "./alerts.js";

const identifier = /^[A-Za-z0-9_.:-]{1,128}$/;
const label = /^[a-z][a-z0-9_.-]{0,47}$/;
const windowMs = 60000;
const capacity = 1024;

export class PermissionMonitor {
  #actions;
  #threshold;
  #notify;
  #secret = randomBytes(32);
  #recent = new Map();
  #cooldowns = new Map();

  constructor({service, actions, threshold = 4, webhook, extensions} = {}) {
    if (typeof service !== "string" || !/^[a-zA-Z0-9_.-]{1,80}$/.test(service))
      throw new Error("Use a short service label");
    if (!Array.isArray(actions) || actions.length < 2 || actions.length > 32 ||
        ![...actions].every(a => typeof a === "string" && label.test(a)) ||
        new Set(actions).size !== actions.length)
      throw new Error("Choose 2–32 distinct, fixed action labels");
    if (!Number.isInteger(threshold) || threshold < 2 || threshold > actions.length)
      throw new Error("Threshold must be between 2 and the number of actions");
    this.#actions = new Set(actions);
    this.#threshold = threshold;
    this.#notify = alerts(service, undefined, webhook, 0, false, extensions);
  }

  // A local correlation label, scoped to this monitor's lifetime.
  groupId({workspace, account} = {}) {
    if (![workspace, account].every(s => typeof s === "string" && identifier.test(s))) return;
    return createHmac("sha256", this.#secret).update(workspace + "\0" + account)
      .digest("hex").slice(0, 32);
  }

  denied({workspace, account, action} = {}) {
    if (typeof action !== "string" || action.length > 48 || !this.#actions.has(action)) return;
    const group = this.groupId({workspace, account});
    if (!group) return;
    const now = performance.now(), cutoff = now - windowMs;
    // Both maps are ordered by last update. Prune lazily, without timers.
    for (const [key, at] of this.#cooldowns) {
      if (at > cutoff) break;
      this.#cooldowns.delete(key);
    }
    for (const [key, entry] of this.#recent) {
      if (entry.at > cutoff) break;
      this.#recent.delete(key);
    }
    if (this.#cooldowns.has(group)) return;
    const seen = this.#recent.get(group)?.seen ?? new Map();
    this.#recent.delete(group);
    for (const [key, at] of seen) if (at <= cutoff) seen.delete(key);
    seen.set(action, now);
    if (seen.size >= this.#threshold && this.#cooldowns.size < 60) {
      this.#cooldowns.set(group, now);
      try {
        this.#notify("paxarc.permission_probe", randomBytes(16).toString("hex"),
          {group, actions: [...seen.keys()].sort()});
      } catch {
        // The host must still return its denial if a log sink fails.
      }
      return;
    }
    if (this.#recent.size >= capacity) this.#recent.delete(this.#recent.keys().next().value);
    this.#recent.set(group, {at: now, seen});
  }
}
