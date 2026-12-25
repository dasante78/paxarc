// A reference connects decoy links, never identifies a visitor. Keep log IDs private.
import {randomBytes} from "node:crypto";

const opaque = () => randomBytes(16).toString("hex");

export function timelines() {
  const trails = new Map();
  return (record, ref) => {
    const now = performance.now();
    for (const [key, trail] of trails) {
      if (trail.expires > now) break;
      trails.delete(key);
    }
    if (!trails.has(ref)) {
      if (trails.size >= 256) trails.delete(trails.keys().next().value);
      ref = opaque();
      trails.set(ref, {id: opaque(), expires: now + 600000, total: 0, steps: []});
    }
    const trail = trails.get(ref);
    if (trail.steps.length === 8) trail.steps.shift();
    const {at, event, path, method, resource, game} = record;
    trail.steps.push({at, event, path, method, resource, game});
    record.timeline = {id: trail.id, total: ++trail.total, steps: trail.steps.slice()};
    return ref;
  };
}

export function splitRef(query) {
  const match = query.length <= 68 && /^(?:(record=(?:[a-z]+(?:\.json)?|\.env|tree\.[0-9]{2}\.[0-9a-f]{12}|x-[a-z][a-z0-9-]{0,19}))&)?ref=([0-9a-f]{32})$/.exec(query);
  return match ? [match[1] ?? "", match[2]] : [query, undefined];
}

export function linked(data, ref) {
  if (!ref) return data;
  const tag = path => path + (path.includes("?") ? "&" : "?") + "ref=" + ref;
  const result = {...data};
  if (data.recovery) result.recovery = tag(data.recovery);
  if (data.links)
    result.links = Object.fromEntries(Object.entries(data.links).map(([k, v]) => [k, tag(v)]));
  if (data.releases)
    result.releases = data.releases.map(row => ({...row, paths: row.paths.map(tag)}));
  return result;
}
