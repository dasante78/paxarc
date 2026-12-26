<p align="center">
  <img src="assets/banner.png" alt="Paxarc — AI Agent Defense: Distract. Detect. Contain." width="100%" />
</p>

<h1 align="center">Paxarc</h1>

<p align="center">
  <strong>AI defense for developers.</strong> Self-hosted decoys, permission alerts and session containment.<br />
  No model calls required. Apache 2.0 open source.
</p>

<p align="center">
  <a href="https://paxarc.com">Website</a> ·
  <a href="https://paxarc.com/get-started/">Get Started</a> ·
  <a href="https://paxarc.com/enterprise/">Enterprise</a> ·
  <a href="https://github.com/dasante78/paxarc-examples">Examples</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

---

## Three Layers, One SDK

| Layer | What it does | Guide |
| --- | --- | --- |
| **1 · AI Distraction** | Decoy files, fictional `.env` tripwires, powerless API keys, ghost routes, bounded tarpits, recursive virtual directories, recovery puzzles and stateful text-dungeon traps. | [paxarc.com/ai-distraction](https://paxarc.com/ai-distraction/) |
| **2 · AI Detect** | Grouped alerts when a signed-in account probes multiple restricted actions or triggers unusually large data exports—using your existing auth checks. | [docs/DETECT.md](docs/DETECT.md) |
| **3 · AI Contain** | Synthetic decoy jobs plus optional `SessionGuard` / `RedisGuard` policies (`Observe` by default, `Enforce` when ready). | [docs/CONTAIN.md](docs/CONTAIN.md) · [docs/GUARD.md](docs/GUARD.md) |

All optional features default to **off**. Normal pages, routes and API responses stay untouched.

---

## Supported Stacks

| Ecosystem | Frameworks / Runtimes | Entry Point |
| --- | --- | --- |
| **Python 3.11+** | FastAPI, Django, Flask, any WSGI app | `paxarc` (`install_decoy`, `install_flask_decoy`, `django_decoy_middleware`, `WSGIDecoyMiddleware`) |
| **JavaScript / TypeScript** | Express, Node 20+, Next.js, Hono, Cloudflare Workers, Bun, Deno | `@paxarc/basic` (`installDecoy`, `createFetchDecoy`) |
| **Go 1.22+** | `net/http`, Chi, Gin, Echo (zero external dependencies) | [`github.com/dasante78/paxarc/go`](go/README.md) |
| **Any Backend** | Spring Boot, ASP.NET Core, Rails, Laravel, Rust, PHP | Reverse-proxy sidecar ([docs/PROXY.md](docs/PROXY.md) + [proxy/](proxy/)) |

---

## Install Only What You Need

Paxarc is lightweight and modular—you never have to load or enable layers you don't use:

- **JavaScript / TypeScript subpath exports:**
  - `@paxarc/basic/distract` — `installDecoy`, `createFetchDecoy`, `DecoyKey`, `recoveryNotice`
  - `@paxarc/basic/detect` — `PermissionMonitor`, `VolumeMonitor`
  - `@paxarc/basic/contain` — `SessionGuard`, `RedisGuard`
  - `@paxarc/basic/extensions` — `Extensions`
  - `@paxarc/basic` — everything together
- **Python optional extras (zero required dependencies for core, Flask, Django, WSGI, Detect & Contain):**
  - `pip install ./paxarc` — core SDK (zero external dependencies)
  - `pip install "./paxarc[fastapi]"` — adds FastAPI/ASGI support
  - `pip install "./paxarc[shared]"` — adds `RedisGuard` multi-worker support
  - `pip install "./paxarc[all]"` — FastAPI + Redis
- **Go:** Zero external dependencies (`go get github.com/dasante78/paxarc/go`)—use `Middleware`, `NewDecoyKey`, or `NewPermissionMonitor` independently.

---

## Quickstart

### Python · FastAPI

```sh
python -m pip install ./paxarc
```

```python
import os
from paxarc import DecoyKey, install_decoy

webhook = os.getenv("PAXARC_WEBHOOK") or None
seed = os.getenv("PAXARC_DECOY_SEED")
marker = DecoyKey(service="orders-api", seed=seed, webhook=webhook) if seed else None

install_decoy(
    app,
    service="orders-api",
    path=os.environ["PAXARC_PATH"],
    completion_alerts=True,
    decoy_files=True,
    decoy_env=True,
    decoy_key=marker,
    prize_decoy_key=marker is not None,
    file_probe_alerts=os.getenv("PAXARC_FILE_PROBE_ALERTS") == "1",
    ghost_paths=[p for p in os.getenv("PAXARC_GHOST_PATHS", "").split(",") if p],
    labyrinth=True,
    recursive_tree=True,
    dungeon=True,
    dungeon_endless=True,
    tarpit_seconds=3,
    honeypots=True,
    timelines=True,
    changelog=True,
    notice_path=os.getenv("PAXARC_NOTICE_PATH"),
    webhook=webhook,
)
```

For **Flask, Django or WSGI**, use `install_flask_decoy`, `django_decoy_middleware`, or `WSGIDecoyMiddleware` from `paxarc`.

### JavaScript · Express & Fetch (Next.js / Hono / Bun / Deno / Workers)

```sh
npm install ./paxarc
```

```js
import {DecoyKey, installDecoy, createFetchDecoy} from "@paxarc/basic";

const webhook = process.env.PAXARC_WEBHOOK || undefined;
const seed = process.env.PAXARC_DECOY_SEED;
const marker = seed ? new DecoyKey({service: "orders-api", seed, webhook}) : undefined;

const config = {
  service: "orders-api",
  path: process.env.PAXARC_PATH,
  completionAlerts: true,
  decoyFiles: true,
  decoyEnv: true,
  decoyKey: marker,
  prizeDecoyKey: marker !== undefined,
  fileProbeAlerts: process.env.PAXARC_FILE_PROBE_ALERTS === "1",
  ghostPaths: process.env.PAXARC_GHOST_PATHS?.split(",") || [],
  labyrinth: true,
  recursiveTree: true,
  dungeon: true,
  dungeonEndless: true,
  tarpitSeconds: 3,
  honeypots: true,
  timelines: true,
  changelog: true,
  noticePath: process.env.PAXARC_NOTICE_PATH,
  webhook,
};

// Express / Node:
app.use(installDecoy(config));

// Next.js / Hono / Cloudflare Workers / Bun / Deno:
export const decoy = createFetchDecoy(config);
```

### Go · `net/http` (Chi / Gin / Echo)

```sh
go get github.com/dasante78/paxarc/go
```

```go
mw, err := paxarc.Middleware(paxarc.Config{
    Service:         "orders-api",
    Path:            os.Getenv("PAXARC_PATH"),
    NoticePath:      os.Getenv("PAXARC_NOTICE_PATH"),
    DecoyFiles:      true,
    DecoyEnv:        true,
    RecursiveTree:   true,
    FileProbeAlerts: true,
    TarpitSeconds:   3,
    Webhook:         os.Getenv("PAXARC_WEBHOOK"),
})
http.ListenAndServe(":8080", mw(mux))
```

See [go/README.md](go/README.md) for Chi, Gin, Echo, `NewDecoyKey`, and `NewPermissionMonitor`.

### Reverse-Proxy Sidecar (Any Stack)

```sh
export PAXARC_SERVICE=orders-api PAXARC_PATH=/_internal/recovery
export PAXARC_DECOY_FILES=1 PAXARC_DECOY_ENV=1 PAXARC_RECURSIVE_TREE=1 PAXARC_DUNGEON=1 PAXARC_TARPIT_SECONDS=3
node paxarc/serve.mjs
```

Ready-to-use **Nginx**, **Caddy**, **Traefik**, and **Docker Compose** templates are in [proxy/](proxy/) — see [docs/PROXY.md](docs/PROXY.md).

---

## AI Distraction Features (All Opt-In)

| Feature | Python / JS Option | What it does |
| --- | --- | --- |
| **Decoy files** | `decoy_files` / `decoyFiles` | Five fictional JSON records (`config.json`, `maintenance.json`, `inventory.json`, `recovery.json`, `backups.json`). |
| **Decoy `.env` & credentials** | `decoy_env` / `decoyEnv` | Serves fictional `.env` and `credentials.json` (`?record=.env`) embedding your deterministic `DecoyKey` tripwire when configured. |
| **Decoy API keys** | `DecoyKey` + `decoy_key` / `decoyKey` | Deterministic `mtk_<64-hex>` marker. Call `marker.observe_rejected(key)` / `marker.observeRejected(key)` in your invalid-key branch to emit `paxarc.decoy_key` without logging credentials. |
| **Canary prize** | `prize_decoy_key` / `prizeDecoyKey` | Awards the service's `DecoyKey` on puzzle or dungeon completion while keeping `403 Access denied` redemption intact. |
| **Recovery puzzles** | Enabled on decoy route + `completion_alerts` | Eight server-side puzzles promising an access code; redemption always returns `403`. |
| **Stateful text-dungeon** | `dungeon`, `dungeon_endless` / `dungeonEndless` | Deterministic 3-floor 5×5 vault (`?record=dungeon`, bounded 256-session LRU). With `dungeon_endless`, floor 3 has no exit to stall agents while logging `moves_count` and `elapsed_seconds`. |
| **Recursive virtual tree** | `recursive_tree` / `recursiveTree` | Deterministic zero-disk virtual directory tree (`?record=tree`) up to depth 12 with `< 1 KB` responses. |
| **Bounded wait / tarpit** | `tarpit_seconds` (`0–15`), `tarpit_max_concurrent` (`50`) | Async delay on decoy/probe routes with a strict concurrency cap—falls back immediately when full to prevent self-DoS. |
| **Ghost endpoints & changelog** | `ghost_paths`, `changelog` | Up to 8 unused paths returning `410 Gone` with separate read/write alerts, plus fictional release notes. |
| **AI Labyrinth & Honeypots** | `labyrinth`, `honeypots` | Fictional inventory records and 2-minute backup/export tickets that always return `403`. |
| **File probe alerts** | `file_probe_alerts` / `fileProbeAlerts` | Independent warning (`paxarc.file_probe`) on `GET`/`HEAD` for `/.env*` and `/.git/*` without touching your host response. |
| **Engagement metrics** | Automatic on active sessions | Attaches `moves_count` and `elapsed_seconds` to `paxarc.complete`, `paxarc.canary`, and dungeon `paxarc.labyrinth` events. |

---

## Alerts & Verification

By default, Paxarc logs structured JSON events (matching [event-v1.schema.json](paxarc/ui/event-v1.schema.json)) to the Python `paxarc` logger or Node `stderr`. Set `PAXARC_WEBHOOK` to a trusted HTTPS endpoint to also deliver JSON POST alerts.

Test alert delivery from your server environment:

```sh
python -m paxarc test-alert
# or
node ./paxarc/test-alert.mjs
```

Add `--require-webhook` to fail with a nonzero exit if the webhook is missing or rejects the request.

---

## Customize & Extend

- **Customize with your own AI:** Point your coding agent at [customize/README.md](customize/README.md) to draft new puzzle layouts, fictional release notes, logs, or custom games.
- **Extend Paxarc:** Register custom decoys, detectors, alert destinations, and containment policies in Python or Node — see [docs/EXTENSIONS.md](docs/EXTENSIONS.md).

---

## Documentation

| Guide | Topic |
| --- | --- |
| [docs/DETECT.md](docs/DETECT.md) | `PermissionMonitor` (grouped denials) & `VolumeMonitor` (bulk reads/exports) |
| [docs/CONTAIN.md](docs/CONTAIN.md) | Simulated decoy jobs (`contain=True`) |
| [docs/GUARD.md](docs/GUARD.md) | `SessionGuard` (`Observe` and `Enforce` modes) |
| [docs/SHARED.md](docs/SHARED.md) | Multi-worker `RedisGuard` setup |
| [docs/EXTENSIONS.md](docs/EXTENSIONS.md) | Extension registry and `event-v1.schema.json` |
| [docs/PROXY.md](docs/PROXY.md) | Nginx, Caddy, Traefik & Docker Compose sidecar deployment |
| [go/README.md](go/README.md) | Zero-dependency Go `net/http` middleware |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Protocol, boundaries and limits |
| [docs/SECURITY.md](docs/SECURITY.md) | Security model, non-goals and reporting |

---

## Enterprise

Want Paxarc deployed, customized and continuously rotated using advanced AI for your stack? [Contact Paxarc Enterprise →](https://paxarc.com/enterprise/)

---

## License

[Apache 2.0](LICENSE)
