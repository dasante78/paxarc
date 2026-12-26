# Share containment across workers

Use **RedisGuard** when the same verified session can reach several FastAPI or Node workers. A fake restore can start on one worker, finish on another, and trigger the same decision at a third. The SDK sends only opaque keyed labels, counters, configured action names and synthetic job metadata to your own Redis service. The server sees no raw identity or job handle. Existing [SessionGuard](GUARD.md) stays in memory by default.

## Choose a boundary

- Use one private Redis primary and one service label per application and environment. Keep the same key, mode, threshold and action list on every replica. Use one fresh, dedicated secret per deployment group, generated once with `openssl rand -hex 32` and stored in a secret manager as PAXARC_SHARED_SECRET. Never put secrets in source or requests.
- For network deployments require authenticated TLS with certificate checks, a private endpoint, a dedicated ACL and no eviction. See [Redis security](https://redis.io/docs/latest/operate/oss_and_stack/management/security/). Use a client with short timeouts, bounded connections and no offline command queue. Close clients at shutdown. Configure Redis persistence to meet your recovery needs.
- Follow the [identity and placement rules](GUARD.md#choose-the-boundary). Set the verified workspace, account and non-secret client label before both decoy and private routes. Attach only to selected operations. Always run normal authorization. Keep the app, gateway, and Redis rate limits.
- The Redis version has **async** methods. Await every call to `denied`, `blocked` and `release`. A read or job transition makes a network request. The provided FastAPI dependency and Express middleware handle the await for you.

## FastAPI

Install with `python -m pip install './paxarc[shared]'`. Use a connected asynchronous redis-py client. In the [FastAPI setup](GUARD.md#fastapi), change the guard initialization to the following and use `await guard.denied(request, "data.export")` before your normal rejection.

```python
import os
from redis.asyncio import Redis
from paxarc import RedisGuard

client = Redis.from_url(os.environ["PAXARC_REDIS_URL"], socket_connect_timeout=0.3,
                        socket_timeout=0.5, max_connections=32)
guard = RedisGuard(
    redis=client, secret=os.environ["PAXARC_SHARED_SECRET"],
    service="orders", mode="observe",
    actions=["billing.edit", "data.export", "keys.create", "roles.edit"],
    identify=lambda req: getattr(req.state, "paxarc_identity", None),
    webhook=os.getenv("PAXARC_WEBHOOK") or None,
)
```

In the application's lifespan, check `await client.ping()` at startup and call `await client.aclose()` at shutdown. Keep `Depends(guard.protect)` on private operations and pass `guard=guard, contain=True` to install_decoy.

## Node

Add the node-redis client with `npm install redis`. In the [Express setup](GUARD.md#express), use this guard. Change denial reporting to `await guard.denied(req, "data.export")` inside your async route.

```js
import {createClient} from "redis";
import {RedisGuard} from "@paxarc/basic";

const client = createClient({
  url: process.env.PAXARC_REDIS_URL,
  disableOfflineQueue: true, commandsQueueMaxLength: 128,
  socket: {connectTimeout: 500},
});
client.on("error", () => console.warn("Redis unavailable"));
await client.connect();
const guard = new RedisGuard({
  redis: client, secret: process.env.PAXARC_SHARED_SECRET,
  service: "orders", mode: "observe",
  actions: ["billing.edit", "data.export", "keys.create", "roles.edit"],
  identify: req => req.paxarcIdentity,
  webhook: process.env.PAXARC_WEBHOOK || undefined,
});
```

Keep `guard.protect` after authentication and pass `guard, contain: true` to installDecoy. Close the client at shutdown. Supply a trusted Redis URL. Check that both environment variables are set before starting the service.

## Verify and operate

1. Use a dedicated staging namespace. Start a job on A, request status twice on B, then collect it once. Send two distinct verified denials to each worker. Confirm one grouped warning and one observed match. Test a second session separately.
2. After observation, change all workers together. A live policy marker rejects conflicting configurations. Drain old traffic and allow 301 seconds of inactivity for the marker to expire before changing key, threshold, actions or mode. A new service label starts empty and discards continuity. Treat migrations as a planned change.
3. In enforce mode the same session should receive 403 on a guarded operation on both workers, including after an app worker restarts. Check the decoy remains available. To release early from trusted operator code on any worker, await the [release call](GUARD.md#test-before-enforcement). A failed release raises an error. Verify the result and check the protected operation again.
4. To reproduce the automated cross-runtime check, start a **disposable** Redis server on a private Unix socket. Install the test and shared extras and node-redis. From the SDK root run `PAXARC_TEST_SOCKET=/absolute/path/to/test.sock python -m pytest -q tests/test_shared.py`. The test uses isolated random namespaces and temporary synthetic identities.

## Limits and outages

The [Redis script](paxarc/ui/shared.lua) handles each transition [atomically](https://redis.io/docs/latest/develop/programmability/eval-intro/) using server time. It uses EVAL, TIME, GET, SET, PEXPIRE, HGET, HSET, HDEL, ZADD, ZCARD, ZRANGE, ZRANGEBYSCORE, ZREM, ZREMRANGEBYSCORE and ZSCORE. Restrict the key pattern to the configured service, for example `paxarc:1:{orders}:*`. One namespace allows 60 starts per rolling minute, 120 queued jobs, 1,024 pending sessions, 512 matches, 1,024 account groups and 60 permission alerts per minute. Expired entries are pruned lazily. A match expires after five minutes even during retries.

A failed store operation, mismatched policy or one-second application timeout emits `paxarc.contain_unavailable` at most once a minute per worker. **Enforce denies protected requests if it cannot confirm the decision.** Observe leaves ordinary access unchanged. Failed job operations return 503. Lost denial reports can cause missed matches. A timeout can leave the result unknown if Redis already accepted the command. Verify before retrying. Data loss, failover or eviction can erase restrictions. A failed store can affect every guarded user. Keep recovery and public routes outside this check.

Use guard.group_id in Python or guard.groupId in Node with verified workspace and account labels to correlate permission warnings with private audit records. The label remains stable for the life of the shared key and service name.

The shared scope covers job progress, reported permission denials, session matches, blocking and release. Puzzles, tickets, timelines, volume monitors and webhook delivery remain local. Correlate job events by log ID across workers. Events from different workers can arrive out of order. Pin other decoy protocols to one instance as needed.
