# Paxarc · AI Distraction

Put eight small games on a spare route. Link to them from a GitHub repo. Get a warning when someone makes the first legal move in a round.

The arcade is a decoy. A person, script or AI agent can play. A move alone cannot identify a player or establish an intrusion. Paxarc does not inspect other requests or stop attacks. Keep access controls in place.

## Try it in one minute

With Node.js 20+ in this directory, run the standalone server. It uses only built-in modules.

```sh
PAXARC_REPO=team/project node serve.mjs
```

Open [the arcade](http://127.0.0.1:8040/_arcade/) and tap the bright tile beside the runner. Look for one `paxarc.play` warning in the terminal. More moves in the same round stay quiet. Use the arrows above the board to switch games.

## Add to an existing app

Unpack the source as `./paxarc` beside your application. Choose one integration and reserve an unused path before any catch-all routes.

### FastAPI

From the application directory run `python -m pip install ./paxarc` with Python 3.11+. In your existing app use the last line after creating the app.

```python
from fastapi import FastAPI
from paxarc import protect

app = FastAPI()
protect(app, repo="team/project")
```

### JavaScript

Run `npm install ./paxarc`. In an existing Express app on Node.js 20+ use ES modules and mount at the root before body parsers.

```js
import { protect } from "@paxarc/basic";

app.use(protect({ repo: "team/project" }));
```

For plain Node use `createServer(protect({ repo: "team/project" }))` from `node:http` as in [serve.mjs](serve.mjs). As middleware the handler calls `next()` for other paths. As a standalone server it returns 404 for other paths.

## Add the repo link

1. Host one of the above on a service you control. For a non-web project, use the standalone server behind an HTTPS reverse proxy on the same machine. It binds to loopback on `PORT` or 8040.
2. Replace all occurrences of the example base URL in [ARCADE.md](ARCADE.md) with your service's HTTPS arcade URL. Copy that file into the repo, or use a single game link from the table. Keep the trailing slash. You can change the path with `path="/puzzles"` in Python or `path: "/puzzles"` in JavaScript.
3. Use a distinct server-side `repo` label and route per repository. Verify a test move in the application logs before sharing the link. A public link can attract curious visitors.

A README link works in a repository of any language. GitHub views, clones and offline copies do not send a signal. The label identifies your configured route, not the origin of a visitor.

## Alerts

Warnings contain only `event`, `repo`, `game` and `at` (UTC). Set `PAXARC_WEBHOOK` on the standalone server for optional JSON delivery. For an existing application pass `webhook=os.getenv("PAXARC_WEBHOOK")` in Python after importing `os`, or `webhook: process.env.PAXARC_WEBHOOK` in JavaScript. Use a trusted HTTPS receiver that accepts the four fields. Keep the URL server-side. Logs are still emitted if delivery fails.

See [the HTTP flow and games](ARCHITECTURE.md) and [limits](SECURITY.md). Version 0.3 alpha replaces the previous scanner APIs. Pin the previous release if your application depends on its policies. No model, account or database is required.

## Verify from source

In a full developer checkout, run `python -m pip install '.[test]'`, `python -m pytest -q tests` and `npm test`. The shared tests use Node.js on loopback. The portable kit omits the tests.
