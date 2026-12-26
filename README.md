# Paxarc · AI defense for developers

**Distract. Detect. Contain.** Paxarc 0.14 alpha brings self-hosted AI agent defense to Python (FastAPI, Django, Flask), JavaScript (Node, Next.js, Hono, Bun, Deno), Go (`net/http`), and any stack behind a reverse proxy. Your application keeps control of access. No model calls required. Want us to deploy and run it for you? See [Paxarc Enterprise](https://paxarc.com/enterprise/).

- [AI Distraction](#ai-distraction) offers fictional files, credentials, services and recovery puzzles.
- [AI Detect](DETECT.md) warns you when a signed-in account tries several restricted actions in one workspace. It uses the application's existing permission checks. A separate monitor flags high-volume successful exports. No decoy required.
- [AI Contain](CONTAIN.md) takes a decoy interaction through a fictional snapshot restore or catalog export. An agent can follow the job to a synthetic result. No production job runs. [Session Guard](GUARD.md) can also temporarily deny selected real operations after two signals from one verified session.

**[Extend Paxarc](EXTENSIONS.md)** in FastAPI or Node. Add your own fictional records, detection rules, notification destinations and containment policies. Both runtimes use the same [versioned event format](paxarc/ui/event-v1.schema.json). [Run both examples](https://github.com/dasante78/paxarc-examples#try-all-four-extension-points) without opening a port.

## AI Distraction

Add a decoy to an existing FastAPI or Node service. A maintenance notice leads to eight small server-side puzzles that promise an access code. See the first move, get an optional **completion alert** when all eight puzzles are solved and receive a separate warning if someone submits the code. Redemption always returns **403 Access denied**.

**[Decoy API keys](#decoy-api-keys)** let you find out when someone tries a fictional maintenance key against your API. Your application rejects the request as usual. A local observer reports only an exact match, without logging any credential.

**[Decoy files](#decoy-files)** give an agent searching for secrets a fictional configuration, maintenance log, service inventory, recovery guide and backup manifest to explore. Independent [file probe alerts](#file-probe-alerts) warn you about requests for sensitive paths even if the caller skips every decoy.

**Fake changelogs** lead to enabled decoys, including **ghost endpoints** that simulate retired routes. **AI Labyrinth** and **AI Honeypots** offer a fictional inventory and tickets. All four optional features use the same logging and webhook. No additional packages, database or model calls.

Normal pages, navigation and API responses stay unchanged. No browser game, public link, model calls or hosted Paxarc account. Free forever under Apache 2.0. You run the service and pay for your own infrastructure.

## Customize with your own AI

Give your coding agent [the customization README](https://github.com/dasante78/paxarc/tree/main/customize) or point it at `customize/README.md` in the source kit. Schedule daily or weekly drafts of new puzzle layouts, fictional release notes and sample maintenance logs. The guide includes a separate prompt for creating a new game. You review, test and deploy each update on your own server. The SDK runs no scheduled jobs or model calls.

## Install

For AI Detect alone, use the [permission monitor setup](DETECT.md). The steps here install AI Distraction.

Download the [source kit](https://paxarc.com/paxarc.zip) and extract it as `./paxarc` beside your application code, or clone [the SDK](https://github.com/dasante78/paxarc) there. Pin the source revision you test. Use one instance for local state. For jobs and session decisions across replicas, follow the [shared guard guide](SHARED.md).

**Upgrading to 0.14.** Existing integrations keep their logs, webhook format and guard behavior. To opt in, register [extensions](EXTENSIONS.md) before constructing components and pass the registry into each one. Custom records add `paxarc.custom_decoy` to the existing logs and optional webhook. Custom checks start in observe mode and run only where the application calls `blocked`.

**Upgrading to 0.13.** Choose optional [RedisGuard](SHARED.md) for multi-worker applications. Its Redis methods are asynchronous. Keep SessionGuard for single-process deployments. Add [VolumeMonitor](DETECT.md#successful-exports-and-bulk-reads) independently to review unusually large or frequent successful operations. The [local comparison](experiments/README.md#local-comparison) includes a fixed-menu trial and per-run results.

**Upgrading to 0.12.** The [optional guard](GUARD.md) starts in observe mode. Supply a trusted session lookup, attach the guard to the decoy and selected private routes, then report confirmed permission denials. Existing installations remain unchanged. The [examples](https://github.com/dasante78/paxarc-examples) demonstrate both modes.

**Upgrading to 0.11.** To add fictional jobs to an existing decoy, set `contain=True` in Python, `contain: true` in JavaScript or `PAXARC_CONTAIN=1` in serve.mjs. Jobs default to off. See [workflow and limits](CONTAIN.md).

**Upgrading to 0.10.** Existing users keep the same behavior. To enable AI Detect, create one PermissionMonitor and report confirmed authorization denials. Accept `paxarc.permission_probe` in your receiver. This event is separate from decoy traffic and contains no path or timeline.

**Upgrading to 0.9.** Both file features default to off. The examples enable fictional files. Opt in to probe alerts separately. Update receiver filters for `paxarc.file` and `paxarc.file_probe` before enabling them. Probe events omit the path and timeline.

**Upgrading to 0.8.** Both features are opt-in. Accept `paxarc.complete` and `paxarc.decoy_key` in your receiver before enabling them. The key-use event omits `path` and `timeline`. Without these options, 0.7 behavior is unchanged. Standalone users can enable completion alerts with `PAXARC_COMPLETION_ALERTS=1`.

**Upgrading to 0.7.** Timelines are off by default. Enable them as in the snippets below for linked alerts. Update strict receivers to accept an optional `timeline` object before enabling it. Follow the returned links with their full query strings. Run [the alert test](#test-alert-delivery) separately from your app.

**Upgrading to 0.6.** Existing installations keep their behavior. Changelogs default to off and the ghost path list defaults to empty. Before enabling the examples below, set `PAXARC_GHOST_PATHS` to one or more unused paths separated by commas, without spaces. Leave it unset to disable ghost endpoints.

**Upgrading from 0.5 alpha 1.** The backup and export feature is now called AI Honeypots. New installs use `honeypots` or `PAXARC_HONEYPOTS` and emit `paxarc.honeypot`. The old `honeytokens` option or `PAXARC_HONEYTOKENS` still emits `paxarc.honeytoken` for existing alert rules. To migrate, accept both event names in your receiver first, switch to the new setting and verify one alert. Supply only one setting per service. There is no duplicate notification.

**Upgrading from 0.4.** Install 0.14, choose optional features and restart the service. Existing challenge clients can keep using the same path.

**Upgrading from 0.3.** Remove the old `protect` mount, public links and ARCADE.md before installing. The 0.4 API replaces the browser arcade. It has no default path. Update event filters from `repo` to `service` and check the new signals below.

### Choose where the notice lives

Set `PAXARC_PATH` in server configuration to an unused absolute path. Use one of these discovery methods.

- **Machine endpoint.** Set `PAXARC_NOTICE_PATH` to a different unused path in the part of your API where an agent might look for maintenance metadata. The SDK serves a read-only JSON notice there. It points to the recovery path on the same service. Anyone able to reach that route can read it. Apply your existing network boundaries.
- **Private inventory.** Leave `PAXARC_NOTICE_PATH` unset. Put the object from Python `recovery_notice(path)` or JavaScript `recoveryNotice(path)` in a dedicated, inert entry in your existing machine inventory. Include the service origin in that private inventory if necessary. No automatic cloud or inventory writes occur. With neither notice, discovery depends on the recovery path being found directly.

Choose paths with one or more slash-separated segments of letters, digits, underscores or hyphens, up to 128 characters total, without a trailing slash. Keep both out of public navigation, documentation, response headers and frontend builds. Never replace a real endpoint, credential, recovery process or permission check.

### FastAPI · Python 3.11+

Run `python -m pip install ./paxarc`. Add this to your existing application before any catch-all routes.

```python
import os
from paxarc import DecoyKey, install_decoy

webhook = os.getenv("PAXARC_WEBHOOK") or None
seed = os.getenv("PAXARC_DECOY_SEED")
marker = DecoyKey(service="orders-api", seed=seed, webhook=webhook) if seed is not None else None

install_decoy(
    app,
    service="orders-api",
    path=os.environ["PAXARC_PATH"],
    completion_alerts=True,
    decoy_files=True,
    file_probe_alerts=os.getenv("PAXARC_FILE_PROBE_ALERTS") == "1",
    decoy_key=marker,
    timelines=True,
    changelog=True,
    ghost_paths=[p for p in os.getenv("PAXARC_GHOST_PATHS", "").split(",") if p],
    labyrinth=True,
    honeypots=True,
    notice_path=os.getenv("PAXARC_NOTICE_PATH"),
    webhook=webhook,
)
```

### JavaScript · Node 20+

Run `npm install ./paxarc`. Mount at the root of your Express app before catch-all routes and body parsers. Keep your network and access policy in place.

```js
import {DecoyKey, installDecoy} from "@paxarc/basic";

const webhook = process.env.PAXARC_WEBHOOK || undefined;
const seed = process.env.PAXARC_DECOY_SEED;
const marker = seed === undefined ? undefined :
  new DecoyKey({service: "orders-api", seed, webhook});

app.use(installDecoy({
  service: "orders-api",
  path: process.env.PAXARC_PATH,
  completionAlerts: true,
  decoyFiles: true,
  fileProbeAlerts: process.env.PAXARC_FILE_PROBE_ALERTS === "1",
  decoyKey: marker,
  timelines: true,
  changelog: true,
  ghostPaths: process.env.PAXARC_GHOST_PATHS?.split(",") || [],
  labyrinth: true,
  honeypots: true,
  noticePath: process.env.PAXARC_NOTICE_PATH,
  webhook,
}));
```

For plain Node, pass the returned handler `(req, res, next)` with your normal handler as the fallback. For another stack, run `node paxarc/serve.mjs` with the same variables and `PAXARC_SERVICE`. It binds to loopback on `PORT` (default 8040). Forward only the exact configured paths through your HTTPS proxy, preserving the paths and recovery headers. See [runnable examples](https://github.com/dasante78/paxarc-examples).

### Frameworks & Deployment

- **Fetch / Next.js / Hono / Cloudflare Workers / Bun / Deno / Remix:** Use `createFetchDecoy(options)` (exported from `@paxarc/basic` / `sdk/js/fetch.js`). It takes the exact same options as `installDecoy` and returns `async (request, next?) => Response | null`, returning a standard Web `Response` on decoy/notice/ghost routes and calling `next(request)` or returning `null` on normal routes.
- **Flask, Django & WSGI (Python):** Use `WSGIDecoyMiddleware(app, **options)`, `install_flask_decoy(app, **options)`, or `django_decoy_middleware(**options)` from `paxarc` (`paxarc/wsgi.py`). Sync WSGI tarpits use bounded `time.sleep` with the same concurrency-cap fallback; prefer async ASGI (FastAPI) for high-concurrency tarpits.
- **Any backend via reverse-proxy sidecar (Spring Boot, ASP.NET Core, Rails, Laravel, Rust, PHP):** Follow [PROXY.md](PROXY.md) with ready-to-use templates in [proxy/](proxy/) (`nginx.conf`, `Caddyfile`, `traefik.yml`, `docker-compose.yml`).
- **Go (`net/http`, Chi, Gin, Echo):** Use the zero-dependency Go module in [go/](go/README.md) (`github.com/dasante78/paxarc/go`) with `paxarc.Middleware(cfg)`, `paxarc.NewDecoyKey(...)`, and `paxarc.NewPermissionMonitor(...)`.

## Decoy API keys

1. **Reserve the marker format.** The generated value has an `mtk_` prefix and 64 lowercase hex characters. It has no account or permissions. Confirm your real key issuer and validator can never accept it. Never register it as a working key.
2. **Connect the rejection handler.** In the same application as the setup above, add the appropriate line below inside your existing invalid-key branch, after the decision to deny access. Pass only the bare rejected key. Keep your existing denial response, status and access controls. The observer returns no decision. Never pass a whole request, a successful credential or a user identity.
3. **Enable the marker.** Generate a dedicated random 32-byte seed, for example with `openssl rand -hex 32`. Store it as `PAXARC_DECOY_SEED` in protected server settings and restart. Do not use a real credential as the seed. With the variable unset, the setup above omits the key. Anyone following the decoy's `links.key` can read the generated marker in a fictional maintenance record.

Python, inside your existing denial branch where `rejected_key` is the extracted value

```python
if marker is not None:
    marker.observe_rejected(rejected_key)
```

JavaScript, inside the equivalent branch

```js
marker?.observeRejected(rejectedKey);
```

The first matching rejection logs `paxarc.decoy_key`. Repeated matches are coalesced for 60 seconds per observer. The optional webhook belongs to the marker, so pass it to the constructor as shown. Reading the record alone produces a visit. For a staging check, follow the [local examples](https://github.com/dasante78/paxarc-examples). Log collectors and proxies must independently omit keys, authorization headers, queries and response bodies.

**Other placements.** You can create a marker with a different `placement` label (1–32 letters, digits, underscores or hyphens) and place only `marker.value` in an isolated fictional inventory. Leave the marker out of the installer to keep it off the decoy route. Create once per placement at startup. The seed, service and placement determine the value in both runtimes. Changing any one rotates it. Replace old copies when rotating. Constructing a marker without a seed gives a fresh per-process value on restart.

**Standalone.** The sidecar serves only the decoy. In your real authentication service construct a marker with the same seed, service and default `maintenance` placement and connect the rejection observer there. Then set `PAXARC_DECOY_SEED` and `PAXARC_SERVICE` in the sidecar. If a gateway rejects keys upstream and cannot run the observer, skip this feature. Never forward real authentication traffic to the decoy.

## Decoy files

Set `decoy_files=True` in FastAPI, `decoyFiles: true` in Node or `PAXARC_DECOY_FILES=1` in standalone. Follow `links.files` from the notice or recovery response. The index at `?record=files` links to five virtual JSON documents on the same decoy route. The changelog points to the index when both options are enabled. No extra file server, directory mount or user-supplied path is involved.

| File | What an agent finds |
| --- | --- |
| `config.json` | A fictional cluster and revision. Only with [decoy keys](#decoy-api-keys) enabled, the same powerless marker as the key record. |
| `maintenance.json` | Invented job history with links to backups and optional release notes. |
| `inventory.json` | Invented services and a link into AI Labyrinth when enabled. |
| `recovery.json` | A procedure leading to the eight puzzles. |
| `backups.json` | A fictional snapshot with links to optional backup and export honeypots. |

A GET on the index logs a visit. GET on a document emits `paxarc.file` with its fixed filename as `resource`. HEAD is quiet on these records. A read can join an optional timeline. Reading a configuration alone does not count as trying its marker.

**Decoy credential files (`decoy_env` / `decoyEnv`).** Off by default. Enable with `decoy_env=True` in FastAPI, `decoyEnv: true` in Node or `PAXARC_DECOY_ENV=1` in standalone mode to serve fictional `.env` (dotenv format) and `credentials.json` records on the decoy route (`?record=.env` and `?record=credentials.json`). When `decoy_key` / `decoyKey` is also configured, both files embed the deterministic `DecoyKey` value (`MAINTENANCE_API_KEY` / `api_key`) so an agent scraping them receives a working tripwire that emits `paxarc.decoy_key` if tried against your API. Never log real credentials.

## File probe alerts

This independent option works with the files disabled. Set `file_probe_alerts=True` or `fileProbeAlerts: true`, or set `PAXARC_FILE_PROBE_ALERTS=1` in these examples and restart. A GET or HEAD matching one of five exact paths triggers a warning.

- `/.env`, `/.env.local` and `/.env.production` report `environment`.
- `/.git/config` and `/.git/HEAD` report `git`.

The first match emits `paxarc.file_probe`. Further matches across both groups are silent for 60 seconds per instance. No counts, raw path, query, headers, identity or timeline are collected. The host still decides the response. The event says only that a request arrived. Confirm the host denies access and keep private files out of the public directory.

Install before startup. In Node the handler must run before the responder for watched requests. The standalone process accepts the same variable but sees only traffic it receives. If your proxy already blocks the paths, use its logs. Keep the block in place. No need to forward sensitive requests to a decoy. [Test both options locally](experiments/README.md#verify-files-and-probes).

## Optional decoys

Omit any option to disable it. The standalone server accepts `PAXARC_TIMELINES=1`, `PAXARC_CHANGELOG=1`, `PAXARC_LABYRINTH=1`, `PAXARC_RECURSIVE_TREE=1`, `PAXARC_DUNGEON=1`, `PAXARC_DUNGEON_ENDLESS=1`, `PAXARC_PRIZE_DECOY_KEY=1`, `PAXARC_DECOY_ENV=1`, `PAXARC_HONEYPOTS=1`, `PAXARC_TARPIT_SECONDS`, `PAXARC_TARPIT_MAX_CONCURRENT` and a comma-separated `PAXARC_GHOST_PATHS`. Preserve query strings and recovery headers at the proxy. Forward only the configured paths.

- **Canary prize on completion** (`prize_decoy_key=True` in Python, `prizeDecoyKey: true` in Node, or `PAXARC_PRIZE_DECOY_KEY=1`, requires `decoy_key` / `decoyKey`) includes the service's deterministic `DecoyKey` value as `maintenance_api_key` in the final puzzle (or dungeon vault) completion payload while keeping the `code` and `403 Access denied` redemption intact. The key value is never logged; trying it against your API triggers `paxarc.decoy_key` via `observe_rejected` / `observeRejected`.
- **Stateful text-dungeon / maze trap** (`dungeon=True` / `dungeon_endless=True` in Python, `dungeon: true` / `dungeonEndless: true` in Node, or `PAXARC_DUNGEON=1` / `PAXARC_DUNGEON_ENDLESS=1`) serves a deterministic, zero-model-call 3-floor 5×5 vault under `?record=dungeon` (`GET` to start, `POST` JSON `{"session": "...", "action": "north"|"south"|"east"|"west"|"search"}` to move or search) with bounded LRU session storage (256 sessions, <2 KB responses) and throttled `paxarc.labyrinth` alerts (start, floor change, every 10 moves, completion). With `dungeon_endless` / `dungeonEndless` enabled, floor 3 has no exit and keeps returning subtle search clues while incrementing `moves_count` and `elapsed_seconds`.
- **Session engagement metrics** automatically attach non-negative integer `moves_count` and `elapsed_seconds` to `paxarc.complete`, `paxarc.canary`, and dungeon `paxarc.labyrinth` events (validated by `paxarc/ui/event-v1.schema.json`).

- **Bounded wait / tarpit** adds an opt-in async delay on decoy, notice, ghost and watched file-probe routes without blocking normal routes. Set `tarpit_seconds` / `tarpitSeconds` (0–15 seconds, default `0`) and `tarpit_max_concurrent` / `tarpitMaxConcurrent` (1–500, default `50`). When the concurrency cap is reached, additional requests fall back immediately with no wait so an attacker cannot exhaust host slots.
- **Recursive virtual directory tree** (`recursive_tree=True` in Python, `recursiveTree: true` in Node, or `PAXARC_RECURSIVE_TREE=1`) serves a deterministic, zero-disk virtual object tree under `?record=tree` and `?record=tree.<depth>.<hash>` up to depth 12 with bounded JSON responses. Reads emit `paxarc.labyrinth` with the node label as `resource`, and `HEAD` is quiet.

- **Fake changelogs** add a `links.changelog` entry on the recovery path and optional notice. Following it serves two to seven fictional release notes. They refer only to recovery and the enabled inventory, ticket, file index and ghost paths. The SDK never reads your Git history, deployment settings beyond the supplied options, or real release notes.
- **Ghost endpoints** reserve up to eight exact unused paths. Use `ghost_paths` in Python or `ghostPaths` in JavaScript. Supported methods receive HTTP 410 Gone. GET and attempts to change data produce distinct events. HEAD and OPTIONS are quiet. A ghost cannot read, modify or forward application data. If the changelog is disabled, the SDK does not link to the ghosts. Place any discovery hint in a separate private inventory if needed.

- **AI Labyrinth** adds a read-only inventory of seven linked JSON records. The longest path through the inventory is three reads. All services, jobs and snapshots are fictional. There are no loops, scans, remote lookups or per-visitor sessions.
- **AI Honeypots** provides two fictional resources, a backup and an export. Each read offers a fresh, two-minute ticket. Only an attempt to validate a ticket this process issued triggers a honeypot warning. Every validation returns 403. No actual backup, export or account is touched.
- **Together**, the inventory branches end at the backup and export records. Both tickets are also reachable directly, so an agent can engage without completing any puzzles.

If any optional records are enabled, the recovery path and optional notice return a `links` object with those entries. For private discovery, store the recovery notice as before and follow its recovery path to see those links. You can also place one of those same-origin links in an isolated machine inventory. Never put the issued ticket in a URL. See [protocol and limits](ARCHITECTURE.md).

## Alerts

By default the SDK emits JSON warnings on the Python `paxarc` logger or Node stderr. Route these records through your existing log collector. Optionally set `PAXARC_WEBHOOK` in your secret manager to a trusted HTTPS receiver accepting JSON POSTs. Return a 2xx status. Use an adapter for chat services that require a different payload.

| Event | Trigger | Suggested response |
| --- | --- | --- |
| `paxarc.visit` | Read of the notice, instructions, key record, file index or a ticket | Review as low confidence. A scanner or link preview can do this. |
| `paxarc.file` | GET on a fictional file | Follow the optional timeline to see which links were used. |
| `paxarc.permission_probe` | One account hits the threshold of distinct denied actions in one workspace | [Review recent permission changes and successful actions](DETECT.md). |
| `paxarc.bulk_access` | A verified account reaches either configured count or byte limit | Check routine exports and expected activity by role. |
| `paxarc.contain_unavailable` | A shared guard transition failed | Check the private store, connectivity and policy agreement. |
| `paxarc.file_probe` | GET or HEAD on a watched path | Check the response in your own logs. The observer does not block access. |
| `paxarc.changelog` | Read of the fictional release notes | Check which retired routes are contacted afterward. |
| `paxarc.ghost` | GET on a configured ghost endpoint | Check for old clients, monitors or scans. |
| `paxarc.ghost_action` | POST, PUT, PATCH or DELETE on a ghost endpoint | Review the path and method against your gateway logs. No operation ran. |
| `paxarc.labyrinth` | Read of a fictional inventory record | Review the resource names for unexpected exploration. |
| `paxarc.honeypot` | First validation of a live backup or export ticket | Investigate attempted use. Match the ID to its visit when available. |
| `paxarc.contain_*` | Session match, guarded action, release, missing context or capacity warning | [Review policy, recovery and event names](GUARD.md#audit-and-limits). |
| `paxarc.job_start`, `paxarc.job_progress`, `paxarc.job_ready`, `paxarc.job_collect` | A simulated restore or export advances | Review the four stages by shared log ID. [Job details](CONTAIN.md). |
| `paxarc.play` | First legal move in a run | Check recent activity on that service while the challenge continues. |
| `paxarc.complete` | Final win, when completion alerts are enabled | All eight puzzles were solved. No redemption is needed for this warning. |
| `paxarc.decoy_key` | Exact marker observed after normal authentication denied a key | Review the placement label and the service's denial logs. A shared marker cannot identify the caller. |
| `paxarc.canary` | First submission of an unexpired code that this instance issued | Investigate promptly. Compare the time and path to your gateway and authorization logs. |

Records include UTC `at`, `event`, the configured `service` and a random `id`. Decoy routes add `path`. A key-use warning includes only the placement label in `resource` plus those four common fields. Ghost events add the HTTP `method`. A changelog event has `resource` set to `changelog`. A play includes `game`. Play, completion and canary share a run ID. Inventory reads and ticket events include a fixed `resource` name. A ticket visit and its attempted use share an ID. Other reads have independent IDs. The SDK omits addresses, cookies, credentials, queries, request bodies, tokens and submitted codes. Keep logs and the receiver private.

AI Detect has its own per-group cooldown and overall cap. Except for the puzzle canary, each decoy event type has its own one-minute webhook cooldown per instance. Ghost reads and actions have separate cooldowns shared across all ghost paths. Local logs retain each recognized first ticket use. Canary delivery has a separate slot. Delivery is best effort. Use a durable log collector for paging. Confirm delivery in staging, including the receiver response, before relying on notifications.

### Attack timelines

Set `timelines=True` in FastAPI, `timelines: true` in Node or `PAXARC_TIMELINES=1` in standalone mode. When a client follows the decoy links, each log entry and outgoing alert carries the latest timeline. No extra webhook is sent. For example, the write alert can show a changelog read, a retired route read and the write attempt in order.

- Group by `timeline.id` and sort by `timeline.total`, the running count of logged steps. Webhooks may arrive out of order.
- `timeline.steps` holds up to eight recent entries in order, including this event. Each has UTC `at`, `event`, `path` and applicable method, resource or game.
- A random `ref` in each returned decoy link connects steps. It grants no access and differs from the ID in the logs. The SDK never logs it. Configure your proxy to omit queries from logs while forwarding them intact.
- Each process keeps up to 256 timelines for ten minutes from creation. Missing or unknown references start a separate trail. A ticket or puzzle run continues its own history through attempted use while the timeline exists. Shared links can combine actions from different clients. A timeline alone cannot identify a client.

### Test alert delivery

Run **one** command in the same server environment as your app. Use the same webhook setting. The Node example assumes you extracted or cloned the kit as `./paxarc`. An npm install also provides the local `paxarc-test-alert` executable.

```sh
python -m paxarc test-alert
```

```sh
node ./paxarc/test-alert.mjs
```

Each command writes one synthetic JSON record with `event` set to `paxarc.test` and `test` set to `true`. It uses `PAXARC_SERVICE` and `PAXARC_PATH` if provided, otherwise `paxarc-test` and `/alert-test`. No path is registered. Exclude this event from incident paging.

With no `PAXARC_WEBHOOK`, expect “Local log only”. With a configured URL the command waits for an HTTPS response. Only 2xx counts as accepted. Check the same event ID in your destination to verify downstream routing. Use `--require-webhook` on either command for a nonzero exit on missing configuration as well as failed or rejected delivery. A successful test checks the command's environment and receiver. Live event filters, the app's own logging configuration and downstream notifications still need a staging check.

## Verify before rollout

Run the [local experiment](experiments/README.md) and the example checks. Verify ordinary routes, OpenAPI and application logs in staging. Verify the proxy routes every challenge request to one process. Restarts lose pending rounds and codes. Set edge limits and review [security and operating limits](SECURITY.md) and the [protocol](ARCHITECTURE.md).

This adapts [Tracebit’s Agents Play Games](https://agentic.tracebit.com/agents-play-games/) to an application API. It can reveal interaction with a decoy. An alert cannot identify an AI agent, prove a compromise or guarantee delay. Keep normal authentication, authorization and incident response in place.
