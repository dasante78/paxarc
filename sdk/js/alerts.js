export function alerts(service, route, webhook, extraSlots = 0) {
  const target = webhook == null ? null : new URL(webhook);
  if (target && (target.protocol !== "https:" || target.username || target.password || target.hash || target.port === "0"))
    throw new Error("Use an HTTPS webhook without credentials or fragment");
  let pending = 0, priority = 0;
  const sent = new Map();
  return (event, id, {game, path = route, resource, method} = {}) => {
    const body = JSON.stringify({event, service, path, id, game, resource, method, at: new Date().toISOString()});
    console.warn(body);
    if (!target) return;
    const canary = event === "paxarc.canary";
    if (!canary) {
      const now = performance.now();
      if (now < sent.get(event)) return;
      sent.set(event, now + 60000);
    }
    if (canary ? priority >= 1 : pending >= 2 + extraSlots) return console.warn("Paxarc webhook busy, delivery skipped");
    if (canary) priority++; else pending++;
    fetch(target, {method: "POST", body, headers: {"Content-Type": "application/json"},
      redirect: "error", signal: AbortSignal.timeout(3000)})
      .then(res => {
        if (!res.ok) console.warn("Paxarc webhook rejected alert");
        return res.body?.cancel();
      })
      .catch(() => console.warn("Paxarc webhook delivery failed"))
      .finally(() => { if (canary) priority--; else pending--; });
  };
}
