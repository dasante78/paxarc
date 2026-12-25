# Reverse-Proxy & Sidecar Deployment

Deploy Paxarc **AI Distraction** and **file-probe alerts** in front of any backend stack — **Spring Boot, ASP.NET Core, Ruby on Rails, Laravel, Rust, PHP, Elixir**, or legacy services — without installing a native SDK in the application process.

The standalone sidecar (`serve.mjs`) runs on an internal network or loopback port (`8040` by default). Your reverse proxy forwards **only** the exact configured decoy, notice, ghost, and optional probe paths to the sidecar, while every normal application request goes directly to your upstream service unchanged.

## Included templates

- [proxy/nginx.conf](proxy/nginx.conf) — Nginx exact-path routing with keepalive and tarpit-safe read timeout.
- [proxy/Caddyfile](proxy/Caddyfile) — Caddy v2 `@paxarc` exact-path matcher.
- [proxy/traefik.yml](proxy/traefik.yml) — Traefik v3 dynamic file provider with higher-priority exact `Path(...)` rules.
- [proxy/docker-compose.yml](proxy/docker-compose.yml) — Complete local stack with Nginx, the read-only `serve.mjs` sidecar, and an example upstream service on an internal network.

## Running the sidecar

Start `serve.mjs` beside your reverse proxy with the same environment variables documented in [README.md](README.md):

```sh
PAXARC_SERVICE=orders-api \
PAXARC_PATH=/internal/maintenance-recovery \
PAXARC_NOTICE_PATH=/internal/maintenance-notice \
PAXARC_GHOST_PATHS=/api/v1/legacy-export \
PAXARC_DECOY_FILES=1 \
PAXARC_DECOY_ENV=1 \
PAXARC_RECURSIVE_TREE=1 \
PAXARC_FILE_PROBE_ALERTS=1 \
PAXARC_TIMELINES=1 \
PAXARC_COMPLETION_ALERTS=1 \
node ./paxarc/serve.mjs
```

- By default `serve.mjs` binds to `127.0.0.1:8040`. In a container network (such as `proxy/docker-compose.yml`), set `HOST=0.0.0.0` and keep the container on an internal-only network with no published host port.
- Always run a single sidecar instance per service (or sticky routing by path) so multi-step puzzle rounds and timeline state remain in memory for the same process.
- Configure your proxy to **preserve query strings** (needed for `?record=...` and optional timeline `ref` tokens) and **`X-Recovery-*` request headers**, while **omitting query strings from access logs**.
- If you enable `PAXARC_TARPIT_SECONDS` (up to `15`), ensure your proxy's upstream read timeout is at least `PAXARC_TARPIT_SECONDS + 5` seconds.

## What works via sidecar vs. what needs app hooks

| Capability | Works via sidecar? | Notes |
| --- | --- | --- |
| Recovery puzzles (`paxarc.visit`, `paxarc.play`, `paxarc.complete`, `paxarc.canary`) | Yes | Route exact `PAXARC_PATH` and optional `PAXARC_NOTICE_PATH`. |
| Decoy files & `decoyEnv` (`.env`, `credentials.json`), `recursiveTree`, Labyrinth, Honeypots, Changelog | Yes | Served on `PAXARC_PATH?record=...`. |
| Ghost endpoints (`paxarc.ghost`, `paxarc.ghost_action`) | Yes | Route each exact path in `PAXARC_GHOST_PATHS`. |
| File probe alerts (`paxarc.file_probe`) + bounded tarpit | Yes | Route `/.env`, `/.env.local`, `/.env.production`, `/.git/config`, `/.git/HEAD` to the sidecar (returns `404` after alerting). Keep real secret files out of web roots. |
| Decoy API key tripwire (`paxarc.decoy_key`) | Hybrid | Sidecar serves the deterministic marker when `PAXARC_DECOY_SEED` is set; your app's own auth rejection branch must check rejected keys against the same marker. Never forward real auth traffic to the sidecar. |
| `PermissionMonitor`, `VolumeMonitor`, `SessionGuard` / `RedisGuard` | App hooks required | These inspect authenticated application sessions, authorization denials, and export sizes inside your service, so they require a native SDK or in-app integration. |

## Quick verification

```sh
docker compose -f proxy/docker-compose.yml up -d
curl -i http://127.0.0.1:8080/health
curl -i http://127.0.0.1:8080/internal/maintenance-notice
curl -i "http://127.0.0.1:8080/internal/maintenance-recovery?record=.env"
curl -i http://127.0.0.1:8080/.env
docker compose -f proxy/docker-compose.yml logs paxarc
```
