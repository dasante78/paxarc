import {randomBytes} from "node:crypto";
import {bindExtensions} from "./extensions.js";
import {timelines} from "./timeline.js";

function receiver(webhook) {
  const target = webhook == null ? null : new URL(webhook);
  if (target && (target.protocol !== "https:" || target.username || target.password || target.hash || target.port === "0"))
    throw new Error("Use an HTTPS webhook without credentials or fragment");
  return target;
}

function log(record) {
  const body = JSON.stringify(record);
  console.warn(body);
  return body;
}

async function deliver(target, body) {
  const res = await fetch(target, {method: "POST", body, headers: {"Content-Type": "application/json"},
    redirect: "error", signal: AbortSignal.timeout(3000)});
  await res.body?.cancel();
  return res.status;
}

// Called only by the operator command. No HTTP test route or live cooldowns.
export async function checkAlert(service, path, webhook) {
  const target = receiver(webhook);
  const body = log({event: "paxarc.test", test: true, service, path,
    id: randomBytes(16).toString("hex"), at: new Date().toISOString()});
  return target ? deliver(target, body) : null;
}

export function alerts(service, route, webhook, extraSlots = 0, enabled = false, extensions) {
  if (typeof enabled !== "boolean") throw new TypeError("timelines must be a boolean");
  const {accept} = bindExtensions(extensions, service);
  const track = enabled ? timelines() : null;
  const target = receiver(webhook);
  let pending = 0, priority = 0;
  const sent = new Map();
  function enqueue(event, body) {
    if (!target) return;
    const canary = event === "paxarc.canary";
    // Each monitor applies per-group cooldowns and an overall cap.
    if (!canary && event !== "paxarc.permission_probe" && event !== "paxarc.bulk_access") {
      const now = performance.now();
      if (now < sent.get(event)) return;
      sent.set(event, now + 60000);
    }
    if (canary ? priority >= 1 : pending >= 2 + extraSlots) return console.warn("Paxarc webhook busy, delivery skipped");
    if (canary) priority++; else pending++;
    deliver(target, body)
      .then(status => {
        if (!(status >= 200 && status < 300)) console.warn("Paxarc webhook rejected alert");
      })
      .catch(() => console.warn("Paxarc webhook delivery failed"))
      .finally(() => { if (canary) priority--; else pending--; });
  }
  return (event, id, {game, path = route, resource, method, group, actions, volume, moves_count, elapsed_seconds} = {}, ref) => {
    const record = {event, service, path, id, game, resource, method, at: new Date().toISOString()};
    if (moves_count !== undefined) record.moves_count = moves_count;
    if (elapsed_seconds !== undefined) record.elapsed_seconds = elapsed_seconds;
    if (event === "paxarc.permission_probe")
      Object.assign(record, {group, actions, count: actions.length, window_seconds: 60});
    if (event === "paxarc.bulk_access")
      Object.assign(record, {group, count: volume[0], bytes_sent: volume[1], window_seconds: 60});
    const issued = track?.(record, ref);
    accept?.(record);
    enqueue(event, log(record));
    return issued;
  };
}
