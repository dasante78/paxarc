"""Attach an isolated, in-memory game arcade to FastAPI."""

import re
import secrets
import threading
import time
from collections import deque

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Match, Route, Router

from .alerts import Alerts
from .games import GAMES, UI, legal, play, start

__all__ = ["protect"]

HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}
ASSETS = {
    "/": ("index.html", "text/html"),
    "/arcade.css": ("arcade.css", "text/css"),
    "/arcade.js": ("arcade.js", "text/javascript"),
}


def error(code, message):
    return JSONResponse({"error": message}, status_code=code, headers=HEADERS)


class Arcade:
    def __init__(self, alerts):
        self.alerts = alerts
        self.assets = {name: (UI / name).read_bytes() for name, _ in ASSETS.values()}
        self.sessions = {}
        self.starts = deque()
        self.lock = threading.Lock()

    def begin(self, game, now):
        if game not in GAMES:
            return error(400, "Unknown game")
        while self.starts and now - self.starts[0] >= 60:
            self.starts.popleft()
        if len(self.starts) >= 60:
            return error(429, "Try again in a minute")
        self.starts.append(now)
        self.sessions = {k: v for k, v in self.sessions.items() if v[0] > now}
        if len(self.sessions) >= 256:
            return error(429, "Arcade full")
        return self.save(start(game), now + 600)

    def save(self, state, deadline):
        allowed = (
            []
            if state["won"] or state["moves"] >= 128
            else [i for i in range(16) if legal(state, i)]
        )
        token = None
        if allowed:
            token = secrets.token_hex(16)
            self.sessions[token] = (deadline, state)
        return JSONResponse(
            {**state, "legal": allowed, "token": token}, headers=HEADERS
        )

    def move(self, token, cell, now):
        if not re.fullmatch(r"[0-9a-f]{32}", token) or not re.fullmatch(
            r"[0-9]|1[0-5]", cell
        ):
            return error(400, "Invalid move")
        session = self.sessions.get(token)
        if not session or session[0] <= now:
            self.sessions.pop(token, None)
            return error(409, "Start a new round")
        deadline, state = session
        if not legal(state, int(cell)):
            return error(422, "Choose a legal tile")
        del self.sessions[token]
        play(state, int(cell))
        if state["moves"] == 1:
            self.alerts.first_move(state["game"])
        return self.save(state, deadline)

    async def dispatch(self, request: Request):
        route = "/" + request.path_params["rest"]
        if route in ASSETS or route == "/games":
            if request.method not in ("GET", "HEAD"):
                return error(405, "Use GET")
            if route == "/games":
                return JSONResponse(GAMES, headers=HEADERS)
            file, mime = ASSETS[route]
            return Response(self.assets[file], media_type=mime, headers=HEADERS)
        if route not in ("/start", "/move"):
            return error(404, "Not found")
        if request.method != "POST":
            return error(405, "Use POST")
        h = request.headers
        if h.get("sec-fetch-site", "none") not in ("none", "same-origin"):
            return error(403, "Cross-site play disabled")
        if "transfer-encoding" in h or h.get("content-length", "0") != "0":
            return error(413, "No request body expected")
        if any(
            len(h.getlist("x-arcade-" + key)) > 1 for key in ("game", "token", "cell")
        ):
            return error(400, "Duplicate headers")
        with self.lock:
            now = time.monotonic()
            if route == "/start":
                return self.begin(h.get("x-arcade-game", ""), now)
            return self.move(
                h.get("x-arcade-token", ""), h.get("x-arcade-cell", ""), now
            )


def protect(
    app: FastAPI,
    *,
    repo: str = "local",
    path: str = "/_arcade",
    webhook: str | None = None,
) -> FastAPI:
    """Reserve one unused URL prefix. Install before any catch-all routes."""
    if not re.fullmatch(r"(/[A-Za-z0-9_-]+)+", path) or len(path) > 128:
        raise ValueError("Use a dedicated path such as /_arcade")
    for route in app.routes:
        existing = getattr(route, "path", "")
        if existing == path or existing.startswith(path + "/"):
            raise ValueError("Arcade path already in use")
        for suffix in [*ASSETS, "/games", "/start", "/move"]:
            scope = {"type": "http", "path": path + suffix, "method": "GET"}
            if route.matches(scope)[0] != Match.NONE:
                raise ValueError("Register the arcade before overlapping routes")
    arcade = Arcade(Alerts(repo, webhook))
    routes = [Route("/{rest:path}", arcade.dispatch, methods=["GET", "POST"])]
    app.mount(path, Router(routes, redirect_slashes=False))
    return app
