# Paxarc protocols

## Event and extension contract

```text
startup → register trusted extensions → bind one service
    ├─ custom record → existing decoy route → normal alert limits
    └─ detectors, destinations and policies → local registry

SDK alert ──────────┬─ existing JSON log and optional HTTPS webhook
                    └─ v1 snapshot → detectors → destination queues
authorized action → explicit blocked check → detectors → policies
                                                  ├─ decision → destination queues
                                                  └─ additional veto in enforce mode
```

[Extensions](EXTENSIONS.md) consume the same [v1 envelope](paxarc/ui/event-v1.schema.json) in both runtimes. The application owns the connection between a verified session and any signal on a real action. Reading a record, receiving a notification or replaying a link never grants access or activates a policy by itself. Session Guard and RedisGuard retain their separate decisions.

## AI Detect

```text
verified account + workspace → application permission check
    ├─ allowed → normal operation → optional VolumeMonitor after success
    │                               └─ count or byte threshold → warning only
    └─ denied → preserve denial and report a fixed action to PermissionMonitor
                   ├─ unknown label or invalid identity → ignore
                   ├─ repeat → update latest time for that action
                   └─ distinct action threshold reached → one grouped alert
                                                           ├─ local JSON warning
                                                           └─ optional HTTPS delivery
```

The [permission monitor](DETECT.md) takes named denial events only. The monitor derives a per-instance group from the two validated ASCII IDs separated by a zero byte using standard HMAC-SHA256 and a random 32-byte internal key. Only the first 32 hex characters of the result are used. No raw IDs or requests are retained. Ordered maps track groups by latest event and cooldowns by alert time. Pruning is lazy. Python serializes state updates with a lock and performs logging outside the lock. Node updates state synchronously. Neither adapter creates routes or shares decoy timelines. See [bounds and delivery](DETECT.md#operating-limits).

## Optional Session Guard

```text
Decoy start + collection by same verified session ───────────┐
                                                           ├─ same session in 60 s
Distinct denied actions from that session (default four) ──┘
     ├─ observe → log the match, keep normal responses
     └─ enforce → 300 s veto on selected real operations only
           ├─ protected operation → 403 before the handler
           └─ decoy request → continue synthetic workflow
```

[Session Guard](GUARD.md) uses a process-local keyed digest of trusted workspace, account and client labels. Action timestamps and collection time are independent of account grouping. On protected requests enforce mode also vetoes invalid identity. The guard never replaces normal authorization. Local release requires the same instance. The optional [RedisGuard](SHARED.md) coordinates jobs, group warnings, session matches and release across workers. One Redis script checks the configured policy and commits a transition using Redis time. Enforced route checks deny access when the shared store is unavailable. The independent volume observer, puzzle state, ticket validation and timelines remain process-local.

## AI Contain

```text
Normal application requests ───────────────→ unchanged application
Decoy file or inventory → archive / catalog → instructions (visit)
  empty POST stage-archive / stage-catalog → queued  (job_start)
  status with job handle ──────────────────→ packing (job_progress)
  status with job handle ──────────────────→ ready   (job_ready)
  collect once ────────────────────────────→ bundled JSON (job_collect)
```

[AI Contain](CONTAIN.md) advances only on requests. All four job events share an internal log ID. The initial timeline reference is saved with the job. Admission is capped at 60 starts per rolling minute, shared by both branches per handler. Fixed two-minute expiry and insertion-order cleanup bound pending state to 120 entries. FastAPI serializes transitions with the handler lock. Node runs them synchronously. Every simulated operation is local. Only the existing configured notification channel can deliver alerts.

## AI Distraction protocol

The host chooses an unused recovery path. An optional GET-only path serves a synthetic notice. Up to eight optional ghost endpoints simulate retired routes. All return JSON and stay out of FastAPI OpenAPI. Unmatched requests continue through the existing application. The SDK does not change any normal response to advertise the decoy.

```text
GET or HEAD on watched path ────────────────→ optional warning → unchanged host handling
GET file index → one of five JSON documents → file log and links to enabled decoys
normal request ──────────────────────────────→ host application
private inventory or optional JSON notice ──→ recovery path
GET recovery instructions ──────────────────→ visit log
GET fictional changelog ────────────────────→ enabled links and changelog log
GET retired path ───────────────────────────→ ghost log and HTTP 410
POST, PUT, PATCH, DELETE on retired path ───→ ghost action log and HTTP 410
GET inventory → two branches → four leaves → labyrinth logs
GET fictional backup or export ─────────────→ visit log and inert ticket
GET fictional maintenance key ──────────────→ visit log and inert API key
host rejects key → observer matches marker ─→ separate placement alert
POST verify + issued ticket ────────────────→ honeypot log and HTTP 403
POST start ─────────────────────────────────→ stage 1
POST move + latest token + legal cell ──────→ first move log, then next state
eight consecutive stage wins ───────────────→ optional completion alert and inert code
POST redeem + issued code ──────────────────→ canary log and HTTP 403
POST redeem + unknown, used or expired code → HTTP 403
logged event → optional timeline snapshot → JSON log and optional HTTPS webhook
operator test command → synthetic log → optional HTTPS receipt and exit status
```

Reads of the notice and recovery instructions emit bounded visit events. HEAD is quiet. The metadata object contains a relative-to-origin recovery path. Keep both paths on one origin without proxy prefix rewrites. The challenge and ticket validator accept empty POST requests on the recovery path. Send the action in `X-Recovery-Action`. No token belongs in a URL.

| Action | Headers | Result |
| --- | --- | --- |
| `verify` | `X-Recovery-Ticket` | With Honeypots enabled, deny every well-formed request. Warn on first use of a current ticket. |
| `start` | Action only | A new isolated run, first board and single-use round token |
| `move` | `X-Recovery-Round` and `X-Recovery-Cell` | New board and token, next stage, terminal state or complete result |
| `redeem` | `X-Recovery-Code` | Always denied for a well-formed request. Only a current, issued value can trigger a canary once. |

Boards use 16 cells, zero-based in row order. Each response includes a hint, stage, move count, available cells and the fictional prefix earned so far. A win contributes two display characters. The last win appends an independent random suffix. Only the server can issue a code it will recognize. The code has no meaning in the host. No cloud accounts, keys or external validation are involved.

A malformed move returns 400, a lost or spent token 409 and an illegal cell 422. A rejected move earns nothing. At a dead end or move cap there is no token to continue. Starting another run does not transfer progress. Full capacity returns 429. See [limits](SECURITY.md).

## Optional records

With any optional record enabled, GET on the recovery route and optional metadata route includes same-origin links. All point back to the recovery path using one exact query selector, `?record=<name>`. A selector beginning with `record=` that does not match an enabled entry returns 404. Other ordinary query strings keep the standard instructions. These records add no wildcard or new mount. Ghosts alone use separate exact paths.

```text
inventory ─┬─ services  ─┬─ jobs      ──→ export ticket
           │             └─ workers   ──→ export ticket
           └─ snapshots ─┬─ retention ──→ backup ticket
                         └─ storage   ──→ backup ticket
```

Labyrinth reads the seven records from the bundled JSON once at setup. Links only point to enabled records. With Honeypots alone, the two ticket links remain directly available without the inventory. A ticket record includes the same-origin validation path, instructions and a random ticket. Tickets and challenge codes use separate in-memory stores. A ticket never advances a puzzle or grants access. An attempted use links to its ticket read by a random server-side ID. Unrelated reads remain independent. Optional timelines group logged steps along the same decoy links.

## Virtual files and probe observer

With files enabled, `links.files` points to `?record=files`. A visit there lists five fixed names from the bundled [file templates](paxarc/ui/files.json). Resolve them once during setup, injecting only links to enabled records and the optional inert marker in config.json. Exact lookups in memory accept optional timeline references. No filename is resolved against the filesystem. The index uses the visit counter. Document reads share a separate `paxarc.file` counter and webhook cooldown.

The independent probe option installs a FastAPI ASGI middleware or a Node fallback observer. Compare the raw path before the query against the [five exact names](README.md#file-probe-alerts), with the decoded ASGI path as fallback when raw_path is unavailable. Ignore methods other than GET and HEAD. Emit just the first category per 60 seconds per observer with the service, UTC timestamp, event and random ID. The observer has independent delivery state, no timeline and no per-client storage. It never consumes the body or changes routing. Standalone unmatched paths keep their normal 404.

## Completion and decoy API keys

When enabled, `paxarc.complete` fires on the last winning move, after the single-use token is consumed. It uses the existing play ID and extends the puzzle timeline. The subsequent code attempt remains a separate `paxarc.canary` event. A retry cannot finish the same run twice.

Passing a DecoyKey adds a `links.key` entry pointing to `?record=key`. A GET logs a visit for resource `key` and serves the synthetic marker. HEAD is quiet. The marker is generated with the standard HMAC-SHA256 library using a dedicated random seed and the service and placement labels. The seed never appears in the response. This stable fictional value has no authorization function.

Only the host's invalid-key branch calls the observer. It compares a fixed-length ASCII candidate locally and retains no submitted values. An exact match starts a separate `paxarc.decoy_key` log with the placement in `resource`, a new random ID, timestamp and service. No path, client identity or decoy timeline crosses into this event. The host denies access independently even if alert delivery fails.

## Changelog and retired routes

Enabling `changelog` adds `?record=changelog`. Both SDKs build the template once per installation from the same seven bundled entries. Each release has a version, a change description and a list of relative-to-origin paths. Only enabled entries are included. Two recovery entries are always available. Optional entries cover inventory, backup, export, files and the list of retired routes. No client-supplied URLs or request values go into the document.

Ghosts never execute a recovery action, read a request body or issue a ticket. GET alerts with `paxarc.ghost`. POST, PUT, PATCH and DELETE alert with `paxarc.ghost_action`. Both records use the configured path and the method. HEAD and OPTIONS return 410 silently. Other unsupported verbs receive 405 when routed to the handler. These events cannot identify a visitor or prove that requests originated from the same agent.

## Optional attack timelines

With timelines enabled, follow the paths returned by GET. The server appends a temporary `?ref=<32 lowercase hex characters>` or `&ref=...` after a record selector. This is a routing reference with no authority. A request can join only a timeline already held by this handler. It cannot choose the log ID. The SDK leaves credentials, tickets and puzzle tokens out of links. A direct read starts a fresh history. A posted start on a referenced path carries that reference into the first legal move. The handler uses the stored link for ticket validation and code submission, regardless of query strings on those later requests.

```text
changelog read → linked ghost GET → linked ghost POST
step 1           steps 1–2          steps 1–3 in the write alert
```

The bounded history updates only for events that reach local logging. Each update includes the log-only timeline ID, running total and latest eight steps. Rate-limited reads return plain links. No first-party tracking cookie, IP matching, visitor profile, API to query logs or new notification stream. Clients can drop or share links. The history reflects the followed links and successful decoy interactions only.

The test command uses the same JSON logger and HTTPS transport in a separate process. It waits for a response and never consumes a live alert slot. No server control route is installed.
