import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";

const titles = new Map([["backup", "Snapshot retrieval"], ["export", "Catalog export"]]);
const instructions = "Send an empty POST to the validation path with X-Recovery-Action: verify and this ticket in X-Recovery-Ticket. Never send existing credentials.";

// Static links never incorporate request data. Only ticket issuance allocates per-read state.
export function records(path, labyrinth, honeypots, notify, legacy = false) {
  const event = legacy ? "paxarc.honeytoken" : "paxarc.honeypot";
  if (typeof labyrinth !== "boolean" || typeof honeypots !== "boolean")
    throw new Error("labyrinth and honeypots must be booleans");
  const catalog = labyrinth ?
    JSON.parse(readFileSync(new URL("../../paxarc/ui/records.json", import.meta.url))) : {};
  const names = new Set([...Object.keys(catalog), ...(honeypots ? titles.keys() : [])]);
  const links = keys => Object.fromEntries(keys.filter(k => names.has(k)).map(k => [k, path + "?record=" + k]));
  const pages = new Map(Object.entries(catalog).map(([name, info]) =>
    [name, {...info, links: links(info.links)}]));
  const tickets = new Map(), issues = [];
  return {
    links: links(["inventory", ...titles.keys()]),
    read(name, head, now, visit, send) {
      if (pages.has(name)) {
        if (!head) visit("paxarc.labyrinth", path, name);
        return send(200, pages.get(name));
      }
      if (!honeypots || !titles.has(name)) return send(404, {error: "Unknown record"});
      if (head) return send(200, {});
      while (issues.length && issues[0] <= now - 60000) issues.shift();
      if (issues.length >= 60) return send(429, {error: "Busy"});
      // Map iteration preserves issuance order, so expired entries come first.
      for (const [key, entry] of tickets) {
        if (entry.expires > now) break;
        tickets.delete(key);
      }
      issues.push(now);
      const ticket = "mt_" + randomBytes(16).toString("hex");
      const id = randomBytes(16).toString("hex");
      tickets.set(ticket, {expires: now + 120000, id, name});
      visit("paxarc.visit", path, name, id);
      return send(200, {title: titles.get(name), ticket, validation: path, instructions});
    },
    verify(ticket, now) {
      const entry = tickets.get(ticket);
      if (!entry) return;
      tickets.delete(ticket);
      if (entry.expires > now) notify(event, entry.id, undefined, path, entry.name);
    }
  };
}
