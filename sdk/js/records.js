import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";

const titles = new Map([["backup", "Snapshot retrieval"], ["export", "Catalog export"]]);
const instructions = "Send an empty POST to the validation path with X-Recovery-Action: verify and this ticket in X-Recovery-Ticket. Never send existing credentials.";

// Static links never incorporate request data. Only ticket issuance allocates per-read state.
export function records(path, {labyrinth, honeypots, legacy, changelog, ghosts}, notify) {
  const event = legacy ? "paxarc.honeytoken" : "paxarc.honeypot";
  if (typeof labyrinth !== "boolean" || typeof honeypots !== "boolean")
    throw new Error("labyrinth and honeypots must be booleans");
  const catalog = labyrinth ?
    JSON.parse(readFileSync(new URL("../../paxarc/ui/records.json", import.meta.url))) : {};
  const names = new Set([...Object.keys(catalog), ...(honeypots ? titles.keys() : [])]);
  const links = keys => Object.fromEntries(keys.filter(k => names.has(k)).map(k => [k, path + "?record=" + k]));
  const pages = new Map(Object.entries(catalog).map(([name, info]) =>
    [name, {...info, links: links(info.links)}]));
  const entryLinks = links(["inventory", ...titles.keys()]);
  if (changelog) {
    const targets = new Map(Object.entries(entryLinks).map(([key, url]) => [key, [url]]));
    targets.set("recovery", [path]);
    if (ghosts.size) targets.set("retired", [...ghosts]);
    const entries = JSON.parse(readFileSync(new URL("../../paxarc/ui/changelog.json", import.meta.url)));
    const releases = entries.filter(row => targets.has(row.target))
      .map(({version, change, target}) => ({version, change, paths: targets.get(target)}));
    pages.set("changelog", {title: "Maintenance release history", releases});
    entryLinks.changelog = path + "?record=changelog";
  }
  const tickets = new Map(), issues = [];
  return {
    links: entryLinks,
    read(name, head, now, visit, send) {
      if (pages.has(name)) {
        if (!head) visit(name === "changelog" ? "paxarc.changelog" : "paxarc.labyrinth", {resource: name});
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
      visit("paxarc.visit", {resource: name}, id);
      return send(200, {title: titles.get(name), ticket, validation: path, instructions});
    },
    verify(ticket, now) {
      const entry = tickets.get(ticket);
      if (!entry) return;
      tickets.delete(ticket);
      if (entry.expires > now) notify(event, entry.id, {resource: entry.name});
    }
  };
}
