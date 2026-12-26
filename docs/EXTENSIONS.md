# Extend Paxarc in FastAPI and Node

Add a fictional record, look for a specific behavior, route matching events to a receiver you control and restrict a sensitive operation. Use any subset of these four hooks. Registration is optional and adds no runtime dependency.

[Run the examples](https://github.com/dasante78/paxarc-examples#try-all-four-extension-points) · [Event v1 JSON Schema](paxarc/ui/event-v1.schema.json) · [Security limits](SECURITY.md)

## Start with a fictional ledger

An agent following a link to a fictional audit ledger triggers a detector. An inbox receives the match. Separately, a policy checks whether the **current authorized export** is under review. A public link is shareable. Your application alone knows which authenticated operation is on hold.

```text
GET fictional ledger → v1 event → ledger-read matches → notify inbox

Authorized export → app supplies its review status → review detector
                                                     ↓
                                               hold-export policy
                                                ├─ Observe → record would_block
                                                └─ Enforce → return a veto
```

Create one registry at startup. Pass the same service label to each component. Use an unused, server-configured path on your own service. The examples below assume an existing application named `app`. Replace the console destination with your own short, bounded delivery callback.

### FastAPI

```python
import os
from paxarc import Extensions, install_decoy

extensions = Extensions(service="orders")
extensions.decoy("ledger", {"title": "Audit ledger", "data": {"batch": "Sample 42"}})
extensions.detector("ledger-read", lambda e: e["evidence"].get("resource") == "x-ledger")
extensions.detector("review", lambda e: "on-hold" in e["evidence"].get("signals", []))
extensions.policy("hold-export", lambda e:
    e["evidence"]["operation"] == "orders.export" and "review" in e["matches"])

def notify(event):
    if event["matches"] or event["errors"] or event["type"] == "paxarc.test":
        print(event["id"], event["type"], event["matches"], event["decision"], event["errors"])

extensions.destination("inbox", notify)
install_decoy(app, path=os.environ["PAXARC_PATH"], service="orders", extensions=extensions)

def export_blocked(on_hold: bool) -> bool:
    return extensions.blocked("orders.export", ["on-hold"] if on_hold else [])
```

### Node

```js
import {Extensions, installDecoy} from "@paxarc/basic";

const extensions = new Extensions({service: "orders"})
  .decoy("ledger", {title: "Audit ledger", data: {batch: "Sample 42"}})
  .detector("ledger-read", e => e.evidence.resource === "x-ledger")
  .detector("review", e => e.evidence.signals?.includes("on-hold") ?? false)
  .policy("hold-export", e => e.evidence.operation === "orders.export" && e.matches.includes("review"))
  .destination("inbox", e => {
    if (e.matches.length || e.errors.length || e.type === "paxarc.test")
      console.log(e.id, e.type, e.matches, e.decision, e.errors);
  });

app.use(installDecoy({path: process.env.PAXARC_PATH, service: "orders", extensions}));

function exportBlocked(onHold) {
  return extensions.blocked("orders.export", onHold ? ["on-hold"] : []);
}
```

**Wire the decision into the real operation.** Authenticate and authorize normally. Respect any [Session Guard](GUARD.md) or [RedisGuard](SHARED.md) denial. Just before starting the export, call the helper with a boolean from trusted application state. If it returns true, stop and return 403. If it returns false, all normal permissions and safeguards still apply. Never derive the signal from a request field, link or caller-supplied account.

The default is **observe**. Under review, the destination sees `would_block` and the helper returns false. Verify both paths first. To enforce this additional veto, set `mode="enforce"` in Python or `mode: "enforce"` in Node on **Extensions**. A match now produces `block` and returns true. When review ends, stop passing `on-hold`. The next check returns false. Custom policies run per check and store no holds or timers. The built-in session guard keeps its own mode and expiry.

## Register extensions

Register before attaching any component, calling `test()` or running a check. Each method returns the registry. Limit each kind to 16 unique names matching `[a-z][a-z0-9-]{0,19}`. Never load code from a request. All callbacks run with your application's privileges.

| Method | Contract |
| --- | --- |
| `decoy(name, page)` | Snapshots a title and 1–12 flat text fields under `data`. The record appears as `links["x-" + name]` on the existing decoy. GET emits `paxarc.custom_decoy` with that resource name. HEAD stays quiet. No new host route or file. |
| `detector(name, rule)` | A synchronous boolean predicate on each event. Returning true adds the detector name to `matches`. Each detector sees the same initial snapshot. |
| `policy(name, rule)` | A synchronous boolean predicate on explicit operation checks only. Each policy sees all detector matches. Returning true adds a veto. A false result cannot cancel another veto. |
| `destination(name, sink)` | Receives an independent copy of each final event. Filter in the callback. It may perform bounded I/O or enqueue to a durable system. Its return value never controls access. |

Use short fictional text for titles and values, 1–160 characters beginning with a letter or digit. Remaining characters may include ASCII letters, digits, spaces, periods, commas, parentheses, underscores and hyphens. Field names use the extension name pattern. Never copy real data or credentials into a record. All records share the same 60 custom reads per minute notification limit per installation. Existing log and webhook delivery limits still apply.

Pass `extensions` to each desired source separately. Supported sources include the decoy installer and its optional file observer, `DecoyKey`, `PermissionMonitor`, `VolumeMonitor`, `SessionGuard` and `RedisGuard`. Passing it to a guard includes the guard's permission alerts. Existing components with no registry are unchanged. All SDK events use the existing source limits before dispatch. The existing webhook and JSON logs keep their original structure. Application calls to `blocked()` and `test()` go only to the registry. Register a destination to retain those events.

## Event v1

A notification destination sees an object like this synthetic example.

```json
{
  "version": 1,
  "id": "11111111111111111111111111111111",
  "type": "paxarc.custom_decoy",
  "at": "2026-01-01T09:15:00.000Z",
  "service": "orders",
  "correlation": {"activity_id": "22222222222222222222222222222222"},
  "evidence": {"resource": "x-ledger"},
  "matches": ["ledger-read"],
  "vetoes": [],
  "errors": [],
  "decision": null,
  "mode": null
}
```

- Use `version` to select a parser and `id` to deduplicate delivery. Each event gets a new ID. `at` is UTC. Handle unknown event types without taking action.
- `correlation.activity_id` matches the original log ID for SDK alerts. Multiple events may share it. Optional `timeline_id` connects decoy links and `group` is an opaque monitor label. These fields cannot establish identity.
- `evidence` is limited to the fields in the [schema](paxarc/ui/event-v1.schema.json). It excludes request paths, headers, bodies, credential values, decoy contents and raw account identifiers. Use fixed non-sensitive labels for service, resource and action names. The SDK cannot tell whether a label contains private information.
- `paxarc.operation` contains a fixed operation and up to 16 distinct signals. Each label must match `[a-z][a-z0-9_.-]{0,47}`. The result is `no_veto`, `would_block` or `block`. Other event types have null mode and decision, including built-in guard alerts that describe a separate decision through their type.
- Rule errors include the kind and registered name only. **If at least one policy is registered, any detector or policy error during a check causes a veto in enforce mode and a would-block result in observe mode.** Invalid return types count as errors. Invalid input labels raise a configuration error. Keep callbacks short, deterministic and free of network calls. Never re-enter the app or registry from a callback.

## Verify delivery

Call `extensions.test()` from an operator command and compare its returned event ID with the destination. This sends one synthetic `paxarc.test` through detectors and destinations. Exclude it from paging rules. Run `extensions.flush(3)` in Python or `await extensions.flush(3)` in Node before exiting. The timeout is in seconds. A true result means the queues drained. Check `extensions.stats()` for detector and policy failure counts and each destination's pending, dropped and error counts. Verify acceptance at the final receiver separately. The [existing HTTPS test](README.md#test-alert-delivery) checks the original webhook.

Each destination has an independent FIFO queue of 32 events including the active delivery. Full queues drop the newest event. Delivery is best effort with no retries or persistence. Restarts lose pending entries. Python uses a background thread per active destination with synchronous callbacks. Node accepts promises for destinations and shares the event loop. Use short timeouts and avoid blocking code. A stuck destination can fill its own queue. A rule or destination exception cannot change an existing authorization denial. Callbacks are trusted application code and run without a sandbox.
