// Fictional jobs. One bounded, in-memory store per decoy.
import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";

const opaque = () => randomBytes(16).toString("hex");

export function jobs(notify) {
  const rows = JSON.parse(readFileSync(new URL("../../paxarc/ui/jobs.json", import.meta.url)));
  const starts = [], pending = new Map();
  const pages = new Map(Object.entries(rows).map(([name, {title, source}]) => [name, {
    title, source, action: "stage-" + name,
    instructions: "Send an empty POST here with the action in X-Recovery-Action. For each next action, also send the issued job in X-Recovery-Job. Never send credentials.",
  }]));
  return {
    pages,
    start(name, now, ref, send, owner) {
      while (starts.length && starts[0] <= now - 60000) starts.shift();
      if (starts.length >= 60) return send(429, {error: "Busy"});
      for (const [key, entry] of pending) {
        if (entry.expires > now) break;
        pending.delete(key);
      }
      starts.push(now);
      const job = "job_" + opaque(), id = opaque();
      const trace = notify("paxarc.job_start", id, {resource: name}, ref);
      pending.set(job, {expires: now + 120000, name, id, ref: trace, polls: 0, owner});
      return send(202, {job, state: "queued", next: "status"});
    },
    advance(token, action, now, send, guard, req) {
      const job = pending.get(token);
      if (!job || job.expires <= now) {
        pending.delete(token);
        return send(404, {error: "Job unavailable"});
      }
      const {id, name, ref} = job;
      if (action === "collect") {
        if (job.polls < 2) return send(409, {error: "Job pending", next: "status"});
        pending.delete(token);
        notify("paxarc.job_collect", id, {resource: name}, ref);
        if (job.owner && job.owner === guard?._jobOwner(req)) guard._observe(job.owner, undefined, id);
        return send(200, {state: "complete", source: rows[name].source, ...rows[name].result});
      }
      if (job.polls < 2) {
        const event = ++job.polls === 1 ? "paxarc.job_progress" : "paxarc.job_ready";
        job.ref = notify(event, id, {resource: name}, ref);
      }
      if (job.polls === 1) return send(202, {state: "packing", next: "status"});
      return send(200, {state: "ready", next: "collect"});
    }
  };
}
