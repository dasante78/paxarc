# Share restrictions across Python and Node hosts

For a Node application, see the [Node coordinator client](../sdk/js/LIVE.md). Run `PYTHONPATH=. python sdk/js/coordinator-smoke.py` after installing the Python FastAPI extra and Node development dependencies to verify common counters, approval, rollback and failure handling on loopback.

A [local Defense](adaptive.md) file already works for multiple processes on
one host. For applications on separate hosts, an optional private ASGI service
can own that file. Each connected worker asks the service about a scoped attempt
and reports its outcome. All clients see the same scoped caps, counts and
temporary holds. The original guard's local request and failure counters
remain per process.

Use this only between trusted workers of **one application**. Every holder of
the shared key can submit activity. Keep the coordinator private and control
network access to it. Approval, rollback, inspection and settings remain on
the coordinator host. There is no remote administration API.

## Start a local service

Install the server dependency with `python -m pip install -e '.[fastapi]'`
from the checkout. Generate a new random key for a disposable local test in
one shell. Use your secret manager to distribute a dedicated secret in
production. Never log, commit or paste its value into configuration files.

```sh
export PAXARC_COORDINATOR_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
```

Save the following as `coordinator_service.py` in a private directory. For a
permanent service put its SQLite file on a persistent local volume.

```python
import os

from paxarc import Defense
from paxarc.coordinator import Coordinator

key = bytes.fromhex(os.environ["PAXARC_COORDINATOR_KEY"])
state = Defense("private/coordination.sqlite", threshold=3)
app = Coordinator(state, key=key)
```

```sh
python -m uvicorn coordinator_service:app --host 127.0.0.1 --port 8050 --no-proxy-headers
```

The client and service each require the same 32–128 random bytes. For an
in-process service test, run `python -m pytest tests/test_coordinator.py`.
For a local client, start the server in the background and launch the client
from the same shell so they inherit the same key. Stop the server after the
test and unset the temporary environment variable.

## Connect each application worker

Use an existing FastAPI application and [trusted scope function](adaptive.md#connect-a-trusted-identity).
For WSGI pass the same options to `wrap_wsgi` or `install_flask`.

```python
import os

from paxarc import Policy, protect
from paxarc.coordinator import RemoteDefense

key = bytes.fromhex(os.environ["PAXARC_COORDINATOR_KEY"])
shared = RemoteDefense("http://127.0.0.1:8050", key=key, timeout=0.25)
protect(app, Policy(mode="protect"), defense=shared, scope=scope)
```

Use a dedicated HTTPS origin for other hosts. Only exact HTTP loopback
addresses `127.0.0.1` and `[::1]` are accepted. The service checks the ASGI
transport, including both socket addresses for plain HTTP. Terminate TLS
on the private service with a certificate trusted by the clients. Disable
untrusted forwarded headers. The client verifies certificates and does not
follow redirects. Keep hosts' clocks synchronized within 30 seconds.

### Inspect and adjust locally

Open the file from a trusted operator process on the coordinator host. For
example, after exercising a synthetic account in a test environment, inspect
`state.incidents()`, preview its ID and follow the [approval workflow](adaptive.md#operate-the-store).
For a tenant or account cap, use the same key to translate the verified IDs
into the identifiers seen by the service.

```python
import os

from paxarc import Defense
from paxarc.coordinator import scope_ids

state = Defense("private/coordination.sqlite", create=False)
key = bytes.fromhex(os.environ["PAXARC_COORDINATOR_KEY"])
account = scope_ids(key, "demo", "reader")
state.set_limit("export", 5, **account)
```

Omit the actor in `scope_ids` for a tenant-wide cap. Use `state.set_limit("export", 20)`
for a per-account default. Do not mix direct local applications and remote
workers on the same file. The two paths derive different identifiers.
Changing the key changes those identifiers and invalidates existing scoped
limits and holds for new traffic. Coordinate cutover across workers, review
active holds and reapply caps before resuming traffic.

## Protocol and operating limits

- Only authenticated `POST /v1/attempt` and `POST /v1/outcome` are accepted.
  The worker sends keyed identity digests, the operation label and enforcement
  flag. The response contains a single-use ticket, reason and retry interval.
  The outcome includes that ticket, status, local counts, decision and window.
  Payloads, headers, raw user IDs, paths and custom signals stay out of the
  protocol. Treat pseudonyms and counts as sensitive.
- Messages use HMAC-SHA256 with separate contexts for identities, requests and
  replies. Signatures bind replies to the request nonce. The service caches
  accepted nonces and stores tickets in SQLite. Tickets expire after five
  minutes or the retention interval, whichever is shorter. Expired receipts
  are pruned during subsequent coordination calls. A late or failed outcome
  can leave an attempt without a response record.
- Every scoped request adds up to two synchronous round trips. ASGI offloads
  guard calls to worker threads. Keep hooks thread-safe. A WSGI worker waits
  for the replies. The per-socket-operation timeout defaults to 0.25 seconds,
  at most 5 seconds. DNS and total request time can take longer. The client
  does not retry. Budget for these costs before enabling coordination.
- By default, an unavailable service or unverified reply causes a scoped
  request that passes local rules to receive 503 with `Retry-After: 1` in
  protect mode. Monitor and alert only record the local decision. Setting
  `on_unavailable="local"` explicitly allows the original guard to decide
  during an outage, which can admit traffic subject to a shared hold. An
  outcome failure logs a generic error and leaves the response unchanged.
- This is one SQLite writer host. Plan for downtime, backups, storage
  retention and capacity. Set request-size, connection and time limits on
  your private service. The application rejects bodies over 4 KiB. Never
  expose it as an internet-facing endpoint.
