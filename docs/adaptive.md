# Review activity and restrict a single operation

Suppose an account starts exporting many more reports than usual. Each export
passes your existing permission checks. Paxarc can count those successes, show
how many earlier requests a temporary restriction would have affected, and pause
exports for that account after approval. Other accounts and other operations
keep working. Continue enforcing authentication, ownership and permissions in
your application.

## Try the complete loop

From a checkout, install the FastAPI and test extras with
`python -m pip install -e '.[fastapi,test]'`. Run this script locally. It uses an
in-process client, a disposable database, one invented account and no model.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.testclient import TestClient
from paxarc import Defense, Policy, protect

app = FastAPI()


@app.get("/reports")
def report():
    return {"title": "Sample report"}


def scope(request):
    if request["path"] == "/reports" and request["method"] == "GET":
        # Only for this single-account test. Replace with verified identity.
        return {"tenant": "demo", "actor": "reader", "operation": "export"}


with TemporaryDirectory() as directory:
    state = Defense(Path(directory) / "demo.sqlite", threshold=3)
    protect(app, Policy(mode="protect"), defense=state, scope=scope)
    with TestClient(app) as client:
        for _ in range(3):
            assert client.get("/reports").status_code == 200
        incident = state.incidents()[0]
        impact = state.preview(incident["id"])
        assert impact["successful"] == impact["would_block"] == 3
        active = state.approve(incident["id"], expected_version=impact["current_version"])
        paused = client.get("/reports")
        assert paused.status_code == 429 and int(paused.headers["retry-after"]) > 0
        state.rollback(incident["id"], expected_version=active["version"])
        assert client.get("/reports").status_code == 200
        print([row["action"] for row in reversed(state.history())])
```

Expected output includes `['pending', 'active', 'rolled_back']`. In a real
application an operator makes the decision outside the request handler.

## Connect a trusted identity

Pair `defense=` and `scope=` in `protect`, `wrap_asgi`, `wrap_wsgi`,
`install_flask` or `Guard`. An outer authentication component must verify and
populate identity **before** Paxarc runs. A FastAPI route dependency runs too
late. An ASGI component can populate `scope["state"]` and a WSGI component can
set `environ["paxarc.state"]`. For example, assume verified string IDs are present
in an authenticated request's state.

```python
def scope(request):
    if request["method"] != "GET" or request["path"] != "/reports":
        return None
    verified = request["state"]
    return {
        "tenant": verified["organization_id"],
        "actor": verified["account_id"],
        "operation": "export",
    }
```

- Supply exactly those three keys. Tenant and actor are nonblank strings of up
  to 256 UTF-8 bytes each. Use stable internal identifiers. Never use an
  unverified header, URL parameter or client-supplied account ID.
- Operation is a public constant of 1–64 ASCII letters, digits, dots, underscores
  or hyphens starting with a letter or digit. Map equivalent endpoints and route
  variants intentionally. Paths and object IDs make poor operation names.
- Returning `None` skips shared counting and recording for that request. Local
  rules still run. Missing or malformed identities should be rejected by your
  authentication layer. Invalid scope values raise a configuration error.
- The local `principal` hook controls the original in-process buckets separately.
  Provide it if local limits should follow a verified user across IPs.

For the CLI workflow, run `paxarc setup` in a private working directory and use
`protect(app, **guard_options(scope))` with `guard_options` from
`paxarc.settings`. The CLI starts in monitor mode by default. The CLI and app must
point to the same `PAXARC_HOME`. Use `paxarc incidents`, then
`paxarc preview ID`. After checking the impact, use
`paxarc approve ID --version VERSION` or `paxarc reject ID --version VERSION`
with the preview's `current_version`. To undo an active hold, preview again and
use `paxarc rollback ID --version VERSION`.

## What triggers a decision

There are two independent settings. Guard policy controls what happens to a
request. Only `Policy(mode="protect")` enforces a block. Monitor and alert can
record `would_block`. Defense mode controls what happens to an incident.

| Defense mode | Result |
| --- | --- |
| `observe` | Creates an observation without approval actions. |
| `approval` (default) | Proposes a temporary hold for an operator to approve or reject. |
| `auto` | Can activate a hold when a protected request reaches the configured success threshold. Review findings and deviations alone still require approval. |

A scope consists of tenant, actor and operation. The first attempt starts a
fixed window. For an incident, Paxarc counts successful 2xx responses whose
status becomes known within that window. It cannot tell if streaming completed
or if a download contained private data. A late response is still recorded.
Concurrent requests already admitted can complete before a hold takes effect.

- **Volume** triggers at `threshold` successes, default 10.
- **Baseline** requires at least three previous windows with attempts. The
  current count must be at least three and greater than three times the average
  successes across up to ten preceding retained windows. A window with attempts
  and no successes contributes zero. Idle time creates no samples.
- **Review** can propose a hold using `state.recommend(event_id, findings)`.
  Pass a list or tuple of pipeline `Finding` objects. A suspicious finding from
  a layer beyond the local guard is required. Already blocked events and events
  at least an hour old are ineligible. Missing or purged IDs raise `ValueError`.
  A model cannot choose a scope, change a limit or approve a hold.

At most one incident groups a scope's activity in one window. In auto mode,
hitting the configured threshold can advance a pending review to an active
hold. Rejecting or rolling back prevents reactivation for that window.
Pending proposals expire one hour after the source event or at the end of
its retention period, whichever comes first. Active holds expire `ttl`
seconds after activation. There is at most
one active hold per scope.

Use separate stores for previews and production. All scoped attempts contribute
to counters, including preview traffic. An operator-approved hold or explicit
cap applies to every protecting worker on the store regardless of who observed
the traffic. Start with approval and check false positives before choosing auto.

## Operate the store

An operator can approve a [temporary per-window cap](supervisor.md#preview-a-partial-restriction) instead of a full pause. Use the same cap for preview and approval. Read the upgrade notes before deploying new and legacy workers.

`Defense(path)` creates a dedicated SQLite file. Supply identical settings when
reopening it, or use `Defense(path, create=False)` to require an existing file
and load its settings. Values are positive integers. Time units are seconds.

| Option | Default | Maximum |
| --- | ---: | ---: |
| `threshold` | 10 | 100,000 |
| `window` | 60 | 3,600 |
| `ttl` | 120 | 3,600 |
| `retention` | 86,400 | 2,592,000 |

Retention must cover both the window and the hold lifetime. Use `status()` to
inspect configuration, totals and policy version. `events()`, `incidents()` and
`history()` return the newest 100 rows first. Each accepts a `limit` from 1 to
10,000. `rules()` lists explicit caps. Timestamps are Unix seconds.

`preview(id)` counts **all retained events** for that scope, all previously
unblocked requests (`would_block`) and all 2xx responses (`successful`). It
illustrates collateral impact and does not predict the next hold's outcome.
Use `expected_version=preview["current_version"]` with `approve`, `reject` and
`rollback`. Active policy changes, including expiry, advance the global version.
On a stale version, inspect the new preview before acting.

### Set explicit limits

```python
state.set_limit("export", 20)                              # Each account
state.set_limit("export", 80, tenant="demo")               # All accounts combined
state.set_limit("export", 5, tenant="demo", actor="reader")
state.set_limit("export", None, tenant="demo", actor="reader")  # Remove this cap
```

Limits of 1–100,000 apply to attempts in the defense window, including attempts
before the cap was set and denied attempts. The tenant window begins at its
first attempt across all accounts. The stricter account or operation cap wins.
Use `expected_version=state.status()["version"]` for concurrent edits. To undo
a cap change, restore its `previous_cap` from history with the same trusted IDs.
Explicit caps remain until changed, even in observe mode. Original local rules
take precedence, then an active hold, the tenant cap and the individual cap.
Shared restrictions return 429 with `Retry-After` in protect mode.

### Review without delaying requests for a model

Use `paxarc investigate --review --propose` for a configured CLI workspace.
An application can instead pass `on_defense_event=callback` to the guard. The
synchronous callback receives `(event_id, event)` after a successful write.
Queue the ID for a trusted worker and return promptly. The event object can
contain projected custom signals. Keep it private. The defense database's
`requests`, `failures` and `window` fields describe the original local guard.
The incident's `count` describes successes in the shared scope.

## Storage and failure behavior

Use local disk in a private application-owned directory. On POSIX the immediate
parent must be owned by the app user and cannot be group or world writable.
The database must be owner-only with a single link. Keep it separate from the
review inbox, Node store, backups and public assets. For separate hosts use
the [private coordinator](coordinator.md).

The store saves keyed scope digests, operation labels, counts, response status,
actions, timing and versions. It omits raw identities, paths, payloads, headers
and custom signals. Pseudonyms can link activity. SQLite is unencrypted and
the digest key is in the same file. Protect the file and backups accordingly.

Asyncio ASGI middleware offloads the guard to worker threads when using the
store. Ensure hooks are thread-safe and do not depend on the event-loop thread.
Expired rows are cleaned on subsequent store operations. Active holds stay
until expiry or rollback. Limits and configuration persist. Retention bounds
age. The [storage ceiling](supervisor.md#upgrade-and-recover) separately bounds database page allocation. Monitor disk usage and writer contention.
The store serializes writes and waits up to roughly 250 ms for a writer.
An unavailable local database logs a generic error and leaves the original
guard in control. An unsuccessful outcome write can miss an incident. Resetting
a guard clears its in-memory buckets only. For reproducible tests run
`python -m pytest tests/test_adaptive.py`.
