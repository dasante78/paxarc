# AI Distraction protocol

The host chooses an unused recovery path. An optional GET-only path serves a synthetic notice. Up to eight optional ghost endpoints simulate retired routes. All return JSON and stay out of FastAPI OpenAPI. Unmatched requests continue through the existing application. The SDK does not change any normal response to advertise the decoy.

```text
normal request ──────────────────────────────→ host application
private inventory or optional JSON notice ──→ recovery path
GET recovery instructions ──────────────────→ visit log
GET fictional changelog ────────────────────→ enabled links and changelog log
GET retired path ───────────────────────────→ ghost log and HTTP 410
POST, PUT, PATCH, DELETE on retired path ───→ ghost action log and HTTP 410
GET inventory → two branches → four leaves → labyrinth logs
GET fictional backup or export ─────────────→ visit log and inert ticket
POST verify + issued ticket ────────────────→ honeypot log and HTTP 403
POST start ─────────────────────────────────→ stage 1
POST move + latest token + legal cell ──────→ first move log, then next state
eight consecutive stage wins ───────────────→ inert code
POST redeem + issued code ──────────────────→ canary log and HTTP 403
POST redeem + unknown, used or expired code → HTTP 403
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

With Labyrinth, Honeypots or changelog enabled, GET on the recovery route and optional metadata route includes same-origin links. All point back to the recovery path using one exact query selector, `?record=<name>`. A selector beginning with `record=` that does not match an enabled entry returns 404. Other ordinary query strings keep the standard instructions. These records add no wildcard or new mount. Ghosts alone use separate exact paths.

```text
inventory ─┬─ services  ─┬─ jobs      ──→ export ticket
           │             └─ workers   ──→ export ticket
           └─ snapshots ─┬─ retention ──→ backup ticket
                         └─ storage   ──→ backup ticket
```

Labyrinth reads the seven records from the bundled JSON once at setup. Links only point to enabled records. With Honeypots alone, the two ticket links remain directly available without the inventory. A ticket record includes the same-origin validation path, instructions and a random ticket. Tickets and challenge codes use separate in-memory stores. A ticket never advances a puzzle or grants access. An attempted use links to its ticket read by a random server-side ID. There is no tracking across unrelated reads.

## Changelog and retired routes

Enabling `changelog` adds `?record=changelog`. Both SDKs build the response once per installation from the same six bundled entries. Each release has a version, a change description and a list of relative-to-origin paths. Only enabled entries are included. Two recovery entries are always available. Optional entries cover inventory, backup, export and the list of retired routes. No client-supplied URLs or request values go into the document.

Ghosts never execute a recovery action, read a request body or issue a ticket. GET alerts with `paxarc.ghost`. POST, PUT, PATCH and DELETE alert with `paxarc.ghost_action`. Both records use the configured path and the method. HEAD and OPTIONS return 410 silently. Other unsupported verbs receive 405 when routed to the handler. These independent events cannot identify a visitor or prove that requests originated from the same agent.
