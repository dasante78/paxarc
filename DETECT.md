# AI Detect

An agent using an ordinary account might try changing billing, exporting data, creating a key and changing roles. AI Detect groups denials from the same account in the same workspace and warns you once. It works independently of AI Distraction. No model, external database, HTTP middleware or hosted account required.

For optional session containment, use [Session Guard](GUARD.md) in place of the standalone monitor in the examples below. An account-wide alert alone cannot trigger a restriction. Guarded sessions need separate evidence of a completed fictional job and distinct denials for the same verified session.

## Where to connect

Use your existing server-side permission check. Create one monitor per service process at startup. **Only report actions your app has already decided to deny for a signed-in account in a verified workspace.** Preserve the original response and authorization policy. Ignore login failures, expired sessions, unknown routes, generic HTTP errors and routine UI permission checks.

Choose 2–32 distinct action names from your application code. Each starts with a lowercase letter and uses up to 48 lowercase letters, digits, underscores, dots or hyphens. Replace the examples with your own static labels. Never copy a URL, parameter or request body into a label. Workspace and account must be stable, opaque server-supplied strings of 1–128 ASCII letters, digits, dots, colons, underscores or hyphens. Convert numeric internal IDs to strings only after validation. Never supply email addresses, access tokens, session IDs or request headers. Unknown actions and invalid IDs are ignored.

## FastAPI

Install with `python -m pip install ./paxarc` from the directory containing the extracted source kit.

```python
import os
from paxarc import PermissionMonitor

monitor = PermissionMonitor(
    service="orders-api",
    actions=["billing.edit", "data.export",
             "keys.create", "roles.edit"],
    webhook=os.getenv("PAXARC_WEBHOOK") or None,
)

def report_denial(workspace_id, account_id, action):
    monitor.denied(
        workspace=workspace_id,
        account=account_id,
        action=action,
    )
```

Use the verified IDs from your authorization context. This example assumes your route already imports `HTTPException` from FastAPI and denies exports with 403.

```python
# In your existing permission check
if not can_export:
    report_denial(workspace_id, account_id, "data.export")
    raise HTTPException(status_code=403)
```

## Node

Install with `npm install ./paxarc` and use ES modules.

```js
import {PermissionMonitor} from "@paxarc/basic";

const monitor = new PermissionMonitor({
  service: "orders-api",
  actions: ["billing.edit", "data.export",
            "keys.create", "roles.edit"],
  webhook: process.env.PAXARC_WEBHOOK || undefined,
});

function reportDenial(workspaceId, accountId, action) {
  monitor.denied({
    workspace: workspaceId,
    account: accountId,
    action,
  });
}
```

Inside the existing authorization failure branch of an Express route, keep its normal denial.

```js
// In your existing permission check
if (!canExport) {
  reportDenial(workspaceId, accountId, "data.export");
  return res.sendStatus(403);
}
```

Repeat the call in the other relevant failure branches, changing the fixed label each time. If you use a central authorization function, report the matching label there once. A standalone decoy process cannot see your app's permission decisions.

## Read a warning

The default is **four distinct denied actions within a rolling 60 seconds**. This is an initial tuning choice. Set `threshold=3` in Python or `threshold: 3` in Node to change it. Allowed range is two through the number of configured actions. A retry refreshes that action's timestamp without increasing the count. After a warning, the group stays quiet for 60 seconds and starts fresh. Other groups remain independent.

A `paxarc.permission_probe` event contains the service, a random event ID, UTC time, a temporary `group` label, sorted `actions`, distinct `count` and `window_seconds`. It excludes raw IDs, paths, IPs, credentials and decoy timelines. To correlate a warning, record the same monitor's `monitor.group_id(workspace=workspace_id, account=account_id)` or `monitor.groupId({workspace: workspaceId, account: accountId})` in your private authorization audit log. The group label changes on restart and cannot identify a user on its own.

Check recent successful operations, permission changes and client startup behavior. A warning alone cannot establish AI use, compromise or malicious intent. Keep the alert for review. Start with local logs and test notifications against a trusted staging receiver before enabling them.

## Operating limits

- Python writes to the paxarc logger. Node writes to stderr. An optional trusted HTTPS webhook receives the same redacted JSON. Two concurrent deliveries per monitor, best effort, no retries or redirects. Busy receivers can miss alerts. Group cooldowns are independent of decoy alerts.
- State lives inside one monitor. The 1,024 most recently active groups are retained with at most 32 timestamps each. Expired state is pruned on subsequent activity. Alerts are capped at 60 per monitor per rolling minute. Old groups can be evicted and bursts beyond the cap can be missed.
- Restarts clear state. Workers and replicas do not share counters. For cross-worker detection, report verified denials to a single observer in an existing authorization service. Multiple independent instances may miss or duplicate warnings.
- [Run the local examples](https://github.com/dasante78/paxarc-examples#verify-the-grouped-alert) to check a complete sequence. The [test alert command](README.md#test-alert-delivery) independently checks the receiver.
