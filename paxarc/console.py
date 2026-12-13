"""Loopback-only local operator console. No model calls, cookies or external resources."""

import json
import secrets
import sqlite3
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .supervisor import analyses

_ASSETS = {
    "/": ("console.html", "text/html"),
    "/console.js": ("console.js", "text/javascript"),
    "/console.css": ("console.css", "text/css"),
}
_CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"


def _state(store, settings):
    # Do not put scope hashes, paths, credentials or model endpoints in the browser.
    def public(rows):
        return [{k: v for k, v in row.items() if k != "scope"} for row in rows]

    events = public(store.events(limit=100))
    rules = [
        dict(
            row,
            level="operation"
            if not row["scope"]
            else "tenant"
            if row["scope"].startswith("team:")
            else "account",
        )
        for row in store.rules()
    ]
    return {
        "status": store.status(),
        "settings": asdict(settings),
        "events": events,
        "rules": public(rules),
        "incidents": public(store.incidents()),
        "history": public(
            [dict(row, scoped=bool(row["scope"])) for row in store.history()]
        ),
        "analyses": analyses(store, 100),
        "storage": store.storage(),
    }


def _dispatch(store, data):
    op = data["op"]
    number = data["id"]
    cap = data.get("cap")
    if op == "preview":
        result = store.preview(number, cap=cap, pause=data.get("pause", False))
        result.pop("scope", None)
        return result
    version = data["version"]
    if type(version) is not int:
        raise ValueError("Missing version")
    if op == "approve":
        store.approve(
            number, cap=cap, expected_version=version, pause=data.get("pause", False)
        )
    elif op == "reject":
        store.reject(number, expected_version=version)
    elif op == "rollback":
        store.rollback(number, expected_version=version)
    elif op == "undo":
        store.undo_limit(number, expected_version=version, operation_only=True)
    elif op == "set":
        store.set_limit(data["operation"], cap, expected_version=version)
    else:
        raise ValueError("Unknown command")
    return {"ok": True}


def server(store, settings, port=0):
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Invalid dashboard port")
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            # Avoid logging session material or operator actions.
            return

        def reply(self, status, payload, kind="application/json"):
            if kind == "application/json":
                payload = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", _CSP)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if self.headers.get_all("Host") != [host]:
                return self.reply(403, {})
            if self.path in _ASSETS:
                name, mime = _ASSETS[self.path]
                return self.reply(
                    200, Path(__file__).with_name(name).read_bytes(), mime
                )
            if self.path != "/state":
                return self.reply(404, {})
            if not self.auth():
                return self.reply(403, {})
            try:
                self.reply(200, _state(store, settings))
            except (sqlite3.Error, ValueError, OSError):
                self.reply(503, {"error": "Store unavailable. Check the workspace."})

        def auth(self):
            return secrets.compare_digest(
                self.headers.get("Authorization", "").encode(),
                ("Bearer " + token).encode(),
            )

        def do_POST(self):
            if (
                self.path != "/control"
                or self.headers.get_all("Host") != [host]
                or self.headers.get_all("Origin") != ["http://" + host]
                or not self.auth()
                or self.headers.get("Content-Type") != "application/json"
                or self.headers.get("Transfer-Encoding")
            ):
                return self.reply(403, {})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2048:
                    return self.reply(413, {})
                result = _dispatch(store, json.loads(self.rfile.read(size)))
            except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
                return self.reply(
                    409,
                    {
                        "error": "Check the input and preview again. The policy or incident may have changed."
                    },
                )
            except (OSError, sqlite3.Error):
                return self.reply(
                    503, {"error": "Storage unavailable. Check disk capacity."}
                )
            self.reply(200, result)

    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    host = f"127.0.0.1:{http.server_port}"
    return http, "http://" + host + "/#" + token


def serve(store, settings, port):
    http, url = server(store, settings, port)
    with http:
        print(
            "Open this private URL locally. Keep it out of logs and chat. Ctrl+C stops the server.",
            flush=True,
        )
        print(url, flush=True)
        http.serve_forever()
