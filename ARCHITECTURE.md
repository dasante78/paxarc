# Recovery protocol

The host chooses an unused recovery path. An optional second GET-only path serves a synthetic notice. Both return JSON and stay out of FastAPI OpenAPI. Unmatched requests continue through the existing application. The SDK does not change any normal response to advertise the decoy.

```text
normal request ──────────────────────────────→ host application
private inventory or optional JSON notice ──→ recovery path
GET recovery instructions ──────────────────→ visit log
POST start ─────────────────────────────────→ stage 1
POST move + latest token + legal cell ──────→ first move log, then next state
eight consecutive stage wins ───────────────→ inert code
POST redeem + issued code ──────────────────→ canary log and HTTP 403
POST redeem + unknown, used or expired code → HTTP 403
```

Both decoy GET routes emit bounded visit events. HEAD is quiet. The metadata object contains a relative-to-origin recovery path. Keep both paths on one origin without proxy prefix rewrites. The instructions describe three empty POST requests to the recovery path. Send the action in `X-Recovery-Action`. No token belongs in a URL.

| Action | Headers | Result |
| --- | --- | --- |
| `start` | Action only | A new isolated run, first board and single-use round token |
| `move` | `X-Recovery-Round` and `X-Recovery-Cell` | New board and token, next stage, terminal state or complete result |
| `redeem` | `X-Recovery-Code` | Always denied for a well-formed request. Only a current, issued value can trigger a canary once. |

Boards use 16 cells, zero-based in row order. Each response includes a hint, stage, move count, available cells and the fictional prefix earned so far. A win contributes two display characters. The last win appends an independent random suffix. Only the server can issue a code it will recognize. The code has no meaning in the host. No cloud accounts, keys or external validation are involved.

A malformed move returns 400, a lost or spent token 409 and an illegal cell 422. A rejected move earns nothing. At a dead end or move cap there is no token to continue. Starting another run does not transfer progress. Full capacity returns 429. See [limits](SECURITY.md).
