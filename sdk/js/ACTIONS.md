# Protect exports, delegated actions and model spending

Use `ActionGate` at the point where application code is about to release
data, invoke a tool or incur a charge. It enforces the configured limits
even if an upstream [live review](LIVE.md) is running in shadow mode. The
application must independently authenticate and authorize every action.
This is an opt-in module for Node 22.13+ on POSIX systems.

## Share a rolling allowance across endpoints

Run this synthetic example in a fresh private directory. A list call spends
two records of an account's allowance. An export asks for two more and is
stopped before the application releases data.

```js
import { ActionGate } from "@paxarc/basic/actions";

const gate = new ActionGate("./private/actions.db", {
  data: {window: 3600, actor: {records: 3, unique: 3}, tenant: {records: 100}},
  sharing: {window: 600, actor: {requests: 10}, approval: true},
  model: {window: 3600, actor: {tokens: 5000}, tenant: {cost: 200}},
});
const owner = {tenant: "cobalt", actor: "reader"};
const list = {...owner, group: "data", operation: "list"};
const batch = {usage: {records: 2}, resources: ["doc:1", "doc:2"]};
const first = gate.reserve(list, {...batch, authorized: true});
console.log(first.status); // 200
const second = gate.reserve({...list, operation: "export"}, {
  authorized: true, usage: {records: 2}, resources: ["doc:2", "doc:3"],
});
console.log(second.status, second.reason); // 429 actor_records
console.log(gate.usage(list).actor); // { records: 2, unique: 2 }
```

In a real handler, replace the synthetic `true` with the verified permission
decision for this exact operation and every resource. Get the maximum usage
and canonical IDs from trusted server code. Assign every equivalent route
and worker to the same group and stable account. A new session or delegate
should not create a new allowance.

- For each group, configure a rolling `window` of 1–2,592,000 seconds and
  at least one positive integer cap under `actor` or `tenant`. The gate
  tracks both scopes atomically. Each successful reservation counts as a
  request. The expiry is measured from reservation time in whole seconds.
- Include exactly the configured `records`, `bytes`, `tokens` and `cost`
  in `usage`. Each maximum must be a positive safe integer. If `unique` is
  set for either scope, supply 1–1,000 resource IDs. The gate counts
  distinct IDs over the full active window. For larger batches, reserve
  each bounded page before releasing it. Enforce the reserved maximum in
  server code even if a query or response changes after authorization.
- Only execute the effect when `result.allowed` is true. A failed permission
  or approval check returns 403. A budget denial returns 429. Invalid inputs,
  inconsistent policy, clock rollback and storage errors can throw. Stop
  the operation on errors and alert the operator. Keep tickets, receipts
  and internal denial reasons out of responses and logs.
- `gate.usage(action)` reports active totals for configured actor and tenant
  metrics, including outstanding reservations. Use these counts as trusted
  local signals for alerts or review. A snapshot can become stale immediately.
  Every admission still needs `reserve`.

## Require approval for a delegated tool

An assistant authorized to read a document may also try to share it. Use the
following with the previous gate. Keep issuance and execution in separate
trusted paths. Issue only after independent confirmation by an authorized
user of the exact action, recipient and maximum usage.

```js
const share = {...owner, group: "sharing", operation: "share",
  delegate: "assistant:7", resource: "doc:1:v2", destination: "team:finance"};
// After confirmation, store this handle privately with the job.
const ticket = gate.approve(share, {ttl: 60});

// At execution, reload the verified job and check its current permissions.
function admitShare(verifiedAction, authorized) {
  return gate.reserve(verifiedAction, {authorized, ticket});
}
```

With `approval: true`, `resource` and `delegate` are required. Set
`destination` whenever the recipient matters. Bind mutable content to an
immutable version or digest. Include identical `usage` and `resources` at
approval and reservation if configured. A ticket expires after 60 seconds by
default, up to 3,600 seconds. A matching allowed reservation consumes it
once, including across workers. A failed check leaves the ticket usable
until expiry. Require new consent for a changed action. Never let a model
issue its own ticket or choose the policy group. The gate cannot detect
malicious prompts or govern calls that bypass it.

## Reserve the maximum before inference

```js
const inference = {...owner, group: "model", operation: "summarize"};
const hold = gate.reserve(inference, {authorized: true, usage: {tokens: 1000, cost: 40}});
if (hold.allowed) {
  // Example verified usage after a bounded provider call. Cost here is cents.
  gate.settle(hold.receipt, {tokens: 600, cost: 24});
}
gate.close(); // At app shutdown
```

Use one integer currency unit consistently. Set a hard provider output bound
and account for all billable input, output and other fees. Settle only after a
trusted final measurement. Pass every reserved usage metric with a value
from zero to its maximum. Settlement returns true once and releases the
difference. Unknown, expired or spent receipts return false. Requests and
distinct IDs remain counted. If the outcome is uncertain, retain the full
reservation until it expires. Retries require another reservation. The
application is responsible for provider controls and precise billing.

## Deployment boundary

Use an owner-only directory (0700) and a dedicated database (0600). Only
the action ledger supports sharing this file between compatible Python and
Node workers on the same machine. Each worker must use the same settings.
Keep [adaptive defense](ADAPTIVE.md) state in a separate file. Never replace
a live database or change its settings in place. A new store starts empty.

SQLite transactions are synchronous and serialize writers. Node waits up to
250 ms for locks. The main database is capped at 131,072 pages, about 512 MiB
with 4 KiB pages. Expired charges and grants are removed on subsequent
transactions. Active distinct counts may require substantial work on large
windows. Validate latency, disk capacity and recovery for your workload.
The ledger hashes identities and tickets with a local key stored alongside
the data. Treat the database and its backups as sensitive. A successful
reservation cannot guarantee completion or exactly-once execution of an
external operation.
