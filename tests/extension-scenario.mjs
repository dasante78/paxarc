// Same service and activity as test_extensions.py. No listening socket.
import assert from "node:assert/strict";
import {DecoyKey, Extensions, SessionGuard, VolumeMonitor, installDecoy} from "../sdk/js/index.js";

const events = [], service = "orders", path = "/private-fixture";
const page = {title: "Audit ledger", data: {batch: "example-only"}};
const extensions = new Extensions({service})
  .decoy("ledger", page)
  .detector("ledger-read", e => e.evidence.resource === "x-ledger")
  .detector("held", e => e.evidence.signals?.includes("on-hold") ?? false)
  .policy("hold-exports", e => e.evidence.operation === "export" && e.matches.includes("held"))
  .destination("capture", e => events.push(e));
page.data.batch = "changed";
const config = {service, extensions};
const id = {workspace: "private-workspace", account: "private-user", client: "private-session"};
const guard = new SessionGuard({...config, identify: () => id, actions: ["write", "read"], threshold: 2});
const key = new DecoyKey(config);
const decoy = installDecoy({...config, path, timelines: true, guard, contain: true, fileProbeAlerts: true});
function request(url, method = "GET", headers = {}) {
  const res = {writeHead(status) { this.status = status; }, end(data) { if (data) this.body = JSON.parse(data); }};
  decoy({url, method, headers: {...headers, authorization: "private-candidate"}}, res);
  return res;
}
const link = request(path + "?ignored=private-query").body.links["x-ledger"];
assert.equal(request(link, "HEAD").status, 200);
assert.equal(request(path + "?record=x-other").status, 404);
assert.equal(request(link).body.data.batch, "example-only");
assert.equal(request("/.env").status, 404);
key.observeRejected(key.value);
for (const action of ["write", "read"]) guard.denied({}, action);
function post(action, job) {
  return request(path, "POST", {"x-recovery-action": action, "x-recovery-job": job}).body;
}
const {job} = post("stage-archive");
for (const action of ["status", "status", "collect"]) post(action, job);
new VolumeMonitor({...config, countLimit: 1}).completed({...id, bytesSent: 123});
assert.equal(extensions.blocked("export", ["on-hold"]), false);
assert.equal(extensions.blocked("export"), false);
extensions.test().evidence.fake = "private-mutation";
assert.ok(await extensions.flush());
console.log(JSON.stringify(events));
