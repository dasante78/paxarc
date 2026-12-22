// Inert inventory markers. Only observe keys the host has already rejected.
import {createHmac, randomBytes, timingSafeEqual} from "node:crypto";
import {alerts} from "./alerts.js";

export class DecoyKey {
  #marker;
  #notify;
  #placement;
  #nextAlert = 0;

  constructor({service, placement = "maintenance", webhook, extensions, seed = randomBytes(32).toString("hex")} = {}) {
    if (typeof service !== "string" || !/^[a-zA-Z0-9_.-]{1,80}$/.test(service))
      throw new Error("Use a short service label");
    if (typeof placement !== "string" || !/^[a-zA-Z0-9_-]{1,32}$/.test(placement))
      throw new Error("Use a short placement label");
    if (typeof seed !== "string" || !/^[0-9a-f]{64}$/.test(seed))
      throw new Error("Use a dedicated 32-byte seed in lowercase hex");
    this.#notify = alerts(service, undefined, webhook, 0, false, extensions);
    this.#placement = placement;
    const context = `paxarc:inventory:v1:${service}:${placement}`;
    this.#marker = Buffer.from("mtk_" + createHmac("sha256", Buffer.from(seed, "hex"))
      .update(context).digest("hex"));
  }

  // Only for fictional inventory. Never register this with a key issuer.
  get value() { return this.#marker.toString(); }

  observeRejected(candidate) {
    if (typeof candidate !== "string" || candidate.length !== this.#marker.length ||
        !/^[\x00-\x7F]+$/.test(candidate) ||
        !timingSafeEqual(this.#marker, Buffer.from(candidate))) return;
    const now = performance.now();
    if (now < this.#nextAlert) return;
    this.#nextAlert = now + 60000;
    try {
      this.#notify("paxarc.decoy_key", randomBytes(16).toString("hex"), {resource: this.#placement});
    } catch {
      // A logging failure must never replace the application's rejection.
    }
  }
}
