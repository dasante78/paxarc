# Limit what a signed-in account or assistant can do

An account reads two cases and then requests a two-case export. Both endpoints permit access. A three-record allowance should stop the export **before the records leave**, even when the second request reaches a different worker.

Use `ActionGate` inside the application at the last safe point before releasing data, dispatching a tool or incurring cost. Keep [request limits](../README.md) and [live review](live.md) on the way in. The action check runs only where you call it. It always enforces its own decisions, including when the request guard is in Preview.

[Node.js guide](../sdk/js/ACTIONS.md) · [FastAPI support desk](https://github.com/dasante78/paxarc-examples/tree/main/apps/actions) · [Operating limits](../SECURITY.md)

## Share one allowance across routes

Run these snippets together on a POSIX system with the Python SDK installed. Use a fresh working directory for each run. The example supplies invented, already verified data.

```python
from dataclasses import replace
from paxarc import Action, ActionGate, Budget

gate = ActionGate("./private/actions.db", {
    "data": Budget(window=3600, actor={"records": 3, "unique": 3}, tenant={"records": 100}),
    "sharing": Budget(window=600, actor={"requests": 10}, approval=True),
    "model": Budget(window=3600, actor={"tokens": 5000}, tenant={"cost": 200}),
})

read = Action(tenant="cobalt", actor="reader", operation="list", group="data")
first = gate.reserve(read, authorized=True, usage={"records": 2}, resources=["doc:1", "doc:2"])
assert first.allowed
export = replace(read, operation="export")
second = gate.reserve(export, authorized=True, usage={"records": 2}, resources=["doc:2", "doc:3"])
assert not second.allowed and second.reason == "actor_records"
assert gate.usage(read)["actor"] == {"records": 2, "unique": 2}
```

In an application, derive the tenant, owner, group, operation, resource IDs and quantities from trusted server state. Replace `True` with a real check for the operation and **every** object. Use the same stable actor for all sessions and delegates of an account. Group equivalent reads, downloads, exports and worker jobs together. The group determines the budget. Avoid a separate allowance per route.

| Metric | What to supply |
| --- | --- |
| `requests` | Automatically counts each accepted reservation, including settled work. |
| `records`, `bytes` | Bound the records and serialized bytes that can leave. A second read counts again. |
| `unique` | Pass `resources` with 1–1,000 canonical identifiers. Distinct resources count once within the rolling window. |
| `tokens`, `cost` | Bound total billed tokens and cost in a consistent integer unit, such as microdollars. |

Configure at least one positive cap. Include exactly the configured quantities across both scopes in `usage`, excluding `requests` and `unique`. Use positive integers up to 2⁵³ − 1. Supply IDs only for `unique`. Bound large exports page by page. Verify the query and enforce the reserved maximum, including when data changes during execution. Never start a stream or dispatch an unbounded job based on an estimate.

### Handle the decision

- Execute only on `result.allowed`. A successful reservation charges both scopes in one transaction.
- Return a generic 403 for a missing right or invalid approval, or 429 for a depleted allowance. Treat receipts, tickets and internal reasons as private. Keep identifiers and raw inputs out of model prompts.
- Invalid inputs, storage failures, inconsistent settings or a backwards clock raise exceptions. Stop the operation, alert the operator and return a service error. Never retry an uncertain side effect automatically.
- `gate.usage(action)` provides totals for configured metrics, including unsettled work. A [local reviewer](signals.md) can use selected counts as signals. A snapshot can be stale immediately. Always call `reserve` at execution.

## Give a tool one specific permission

An assistant asked to summarize a document may request a share instead. Keep the decision to grant permission outside the agent and any content it reads.

```python
share = Action(tenant="cobalt", actor="reader", operation="share", group="sharing",
               resource="doc:1:v2", destination="team:finance", delegate="assistant:7")
# Separate trusted confirmation step after the owner approves these details.
ticket = gate.approve(share, ttl=60)

# At dispatch, independently verify the account, agent and current permissions again.
other = replace(share, destination="team:sales")
assert gate.reserve(other, authorized=True, ticket=ticket).status == 403
assert gate.reserve(share, authorized=True, ticket=ticket).allowed
assert gate.reserve(share, authorized=True, ticket=ticket).status == 403
```

Approval requires a resource and delegate. Use an immutable version or digest that identifies all consequential parameters. Always include the destination for a transfer. Include identical `usage` and the same set of `resources` at approval and execution where configured. Grant lifetime defaults to 60 seconds and cannot exceed 3,600 seconds. A rejected reservation leaves the grant available until expiry. One successful reservation consumes it, even if delivery later fails. Use a separate idempotency mechanism for downstream calls. Never expose approval issuance to the model. This protects a mediated tool action without classifying prompt text.

## Reserve a maximum and settle verified usage

```python
draft = replace(read, group="model", operation="summarize")
hold = gate.reserve(draft, authorized=True, usage={"tokens": 1000, "cost": 40})
assert hold.allowed
# Simulated trusted final meter from a bounded provider call.
assert gate.settle(hold.receipt, usage={"tokens": 600, "cost": 24})
assert gate.usage(draft)["tenant"]["cost"] == 24
```

Account for input, maximum output and all fees. Enforce that maximum in the call itself. Pass each reserved quantity from zero through its original value at settlement. Settlement refunds the unused difference once. Requests and distinct resources stay counted. Unknown, expired or already settled receipts return `False`. If the outcome is unknown, keep the reservation and reconcile independently. Calls made directly with a provider credential bypass the gate. Keep provider-side limits and billing alerts.

## Storage and deployment

- Use a dedicated SQLite file in a private directory (0700, file 0600). The Python and Node action modules can share **this file** on one host. Do not point it at an adaptive store, the coordinator or a network filesystem. All workers must use identical settings. Stop writers and plan for outstanding charges and approvals before changing policy or restoring backups.
- Windows last 1–2,592,000 seconds, measured from admission in whole seconds. Expired entries are removed on the next transaction. Use windows longer than the expected job duration. These are rolling admission limits. They cannot enforce a lifetime billing ceiling or track a long-running job beyond expiry.
- Calls are synchronous and writers serialize. Python waits up to one second for a database lock. Use a worker thread for blocking operations in async applications. The main file is capped at 131,072 pages (about 512 MiB at 4 KiB per page). Monitor disk space, contention and distinct-count latency. Keep windows and batches bounded.
- The store retains keyed digests, amounts, expiry times and the key itself. Protect it and its backups. This store is separate from process-local behavior history and the operator dashboard.
