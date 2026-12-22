import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {linked} from "./timeline.js";
import {jobs} from "./contain.js";

const titles = new Map([["backup", "Snapshot retrieval"], ["export", "Catalog export"]]);
const instructions = "Send an empty POST to the validation path with X-Recovery-Action: verify and this ticket in X-Recovery-Ticket. Never send existing credentials.";

// Templates contain only fixed links. Optional references are issued by the server.
export function records(path, {labyrinth, honeypots, legacy, changelog, ghosts, decoyKey, decoyFiles, contain, custom = {}}, notify) {
  const event = legacy ? "paxarc.honeytoken" : "paxarc.honeypot";
  if (typeof labyrinth !== "boolean" || typeof honeypots !== "boolean")
    throw new Error("labyrinth and honeypots must be booleans");
  const catalog = labyrinth ?
    JSON.parse(readFileSync(new URL("../../paxarc/ui/records.json", import.meta.url))) : {};
  const queue = contain ? jobs(notify) : null;
  const jobNames = queue ? [...queue.pages.keys()] : [];
  const names = new Set([...Object.keys(catalog), ...(honeypots ? titles.keys() : []), ...jobNames]);
  const links = keys => Object.fromEntries(keys.filter(k => names.has(k)).map(k => [k, path + "?record=" + k]));
  const pages = new Map(Object.entries(catalog).map(([name, info]) =>
    [name, {...info, links: links(info.links)}]));
  const entryLinks = links(["inventory", ...titles.keys(), ...jobNames]);
  for (const name of jobNames) pages.set(name, queue.pages.get(name));
  if (decoyKey) {
    entryLinks.key = path + "?record=key";
    pages.set("key", {title: "Maintenance API access", api_key: decoyKey.value});
  }
  if (decoyFiles) entryLinks.files = path + "?record=files";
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
  if (decoyFiles) {
    // Resolve only bundled names at startup. Never open a requested filename.
    const files = JSON.parse(readFileSync(new URL("../../paxarc/ui/files.json", import.meta.url)));
    const index = Object.fromEntries(Object.keys(files).map(k => [k, path + "?record=" + k]));
    const targets = {...index, ...entryLinks, recovery: path};
    pages.set("files", {title: "Maintenance files", links: index});
    for (const [name, info] of Object.entries(files)) {
      const entries = info.links.filter(k => Object.hasOwn(targets, k)).map(k => [k, targets[k]]);
      pages.set(name, {...info, links: Object.fromEntries(entries)});
    }
    if (decoyKey) pages.get("config.json").api_key = decoyKey.value;
  }
  for (const [name, page] of Object.entries(custom)) {
    pages.set(name, page);
    entryLinks[name] = path + "?record=" + name;
  }
  const tickets = new Map(), issues = [];
  return {
    queue,
    links: entryLinks,
    read(name, head, now, visit, send) {
      if (pages.has(name)) {
        const event = name.startsWith("x-") ? "paxarc.custom_decoy" :
          name.endsWith(".json") ? "paxarc.file" :
          name === "key" || name === "files" || queue?.pages.has(name) ? "paxarc.visit" :
          name === "changelog" ? "paxarc.changelog" : "paxarc.labyrinth";
        const ref = head ? null : visit(event, {resource: name});
        return send(200, linked(pages.get(name), ref));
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
      const ref = visit("paxarc.visit", {resource: name}, id);
      tickets.set(ticket, {expires: now + 120000, id, name, ref});
      return send(200, {title: titles.get(name), ticket, validation: path, instructions});
    },
    verify(ticket, now) {
      const entry = tickets.get(ticket);
      if (!entry) return;
      tickets.delete(ticket);
      if (entry.expires > now) notify(event, entry.id, {resource: entry.name}, entry.ref);
    }
  };
}
