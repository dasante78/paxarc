"""PEP 3333 WSGI, Flask, and Django middleware reusing Paxarc's Python decoy core.

For high-concurrency tarpits, prefer async ASGI (FastAPI) so waits do not hold
synchronous worker threads. In WSGI/Django, tarpit delays use bounded time.sleep
with the same concurrency-cap fallback so excess requests return immediately.
"""

from contextlib import suppress
from http import HTTPStatus
import json
import time

from .decoy import HEADERS, NOTICE, _configure_decoy
from .dungeon import MAX_DUNGEON_BODY_BYTES
from .probes import WATCHED, FileProbeMiddleware
from .shared import RedisGuard
from .timeline import linked, split_ref

_RECOVERY_HEADERS = (
    "x-recovery-action",
    "x-recovery-cell",
    "x-recovery-round",
    "x-recovery-code",
    "x-recovery-ticket",
    "x-recovery-job",
)


class _SyncDecoyEngine:
    """Synchronous dispatcher backed by paxarc.decoy.Decoy."""

    def __init__(self, **options):
        if isinstance(options.get("guard"), RedisGuard):
            raise TypeError("RedisGuard requires an async ASGI application")
        cfg = _configure_decoy(**options)
        self.decoy = cfg["decoy"]
        self.metadata = cfg["metadata"]
        self.path = cfg["path"]
        self.notice_path = cfg["notice_path"]
        self.ghosts = frozenset(cfg["ghost_paths"])
        self.tarpit = cfg["tarpit"]
        self.timelines = cfg["timelines"]
        self.probe_observer = (
            FileProbeMiddleware(
                None,
                service=cfg["service"],
                webhook=cfg["webhook"],
                extensions=cfg["extensions"],
                tarpit=cfg["tarpit"],
            )
            if cfg["file_probe_alerts"]
            else None
        )

    def _serialize(self, data, status=200, *, head=False):
        body = json.dumps(data, separators=(",", ":")).encode("utf-8")
        return status, b"" if head else body, len(body)

    def _from_reply(self, response, *, head=False):
        body = bytes(response.body)
        return response.status_code, b"" if head else body, len(body)

    def handle(
        self,
        method: str,
        path: str,
        query_bytes: bytes,
        headers: dict,
        request_obj=None,
        has_body: bool = False,
        body: bytes = b"",
    ):
        """Return (status, body_bytes, content_length) if handled, or None to pass through."""
        method = method.upper()
        is_notice = self.notice_path is not None and path == self.notice_path
        is_ghost = path in self.ghosts
        if path != self.path and not is_notice and not is_ghost:
            if self.probe_observer is not None and method in ("GET", "HEAD"):
                resource = WATCHED.get(path.encode("utf-8", errors="surrogateescape"))
                if resource:
                    with suppress(Exception):
                        self.probe_observer.observe(resource)
                    if self.tarpit is not None:
                        self.tarpit.wait_sync()
            return None

        if self.tarpit is not None:
            self.tarpit.wait_sync()

        head = method == "HEAD"
        if is_ghost:
            if method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                event = "paxarc.ghost" if method == "GET" else "paxarc.ghost_action"
                with self.decoy.lock:
                    ref = split_ref(query_bytes)[1] if self.timelines else None
                    self.decoy.alerts.visit(path, event=event, method=method, ref=ref)
                return self._serialize({"error": "Endpoint retired"}, 410, head=head)
            if method in ("HEAD", "OPTIONS"):
                return self._serialize({"error": "Endpoint retired"}, 410, head=head)
            return self._serialize({"error": "Method not allowed"}, 405, head=head)

        if is_notice:
            if method == "GET":
                with self.decoy.lock:
                    ref = self.decoy.alerts.visit(self.notice_path)
                    return self._serialize(linked(self.metadata, ref), 200)
            if method == "HEAD":
                return self._serialize(self.metadata, 200, head=True)
            return self._serialize({"error": "Use GET"}, 405)

        # Primary decoy path
        query, ref = (
            split_ref(query_bytes) if self.decoy.alerts.timeline else (query_bytes, None)
        )
        if method in ("GET", "HEAD"):
            if self.decoy.dungeon is not None and query == b"record=dungeon":
                with self.decoy.lock:
                    data, code = self.decoy.dungeon.start(
                        time.monotonic(),
                        self.decoy.alerts,
                        ref,
                        head=head,
                    )
                    return self._serialize(data, code, head=head)
            if self.decoy.records and query.startswith(b"record="):
                if len(query) > 32 or not query.isascii():
                    return self._serialize({"error": "Unknown record"}, 404, head=head)
                with self.decoy.lock:
                    data, code = self.decoy.records.read(
                        query[7:].decode("ascii"),
                        head,
                        self.decoy.alerts,
                        time.monotonic(),
                        ref,
                    )
                    return self._serialize(data, code, head=head)
            if method == "GET":
                with self.decoy.lock:
                    return self._serialize(
                        linked(self.decoy.notice, self.decoy.alerts.visit(ref=ref)), 200
                    )
            return self._serialize(self.decoy.notice, 200, head=True)

        if method != "POST":
            return self._serialize({"error": "Use POST"}, 405)

        if headers.get("sec-fetch-site", "none") not in ("none", "same-origin"):
            return self._serialize({"error": "Cross-site request"}, 403)
        if self.decoy.dungeon is not None and query == b"record=dungeon":
            if len(body) > MAX_DUNGEON_BODY_BYTES:
                return self._serialize({"error": "Request body too large"}, 413)
            with self.decoy.lock:
                data, code = self.decoy.dungeon.step(
                    body,
                    time.monotonic(),
                    self.decoy.alerts,
                    self.decoy.codes,
                    NOTICE["redeem"],
                )
            return self._serialize(data, code)
        content_length = headers.get("content-length", "")
        if "transfer-encoding" in headers or (content_length not in ("", "0")) or has_body:
            return self._serialize({"error": "No request body expected"}, 413)
        if any("," in headers.get(key, "") for key in _RECOVERY_HEADERS):
            return self._serialize({"error": "Duplicate header"}, 400)

        owner = None
        if self.decoy.guard and headers.get("x-recovery-action") in (
            "stage-archive",
            "stage-catalog",
            "collect",
        ):
            owner = self.decoy.guard._job_owner(request_obj)
        with self.decoy.lock:
            resp = self.decoy.post(headers, time.monotonic(), ref, owner)
        return self._from_reply(resp)


def _wsgi_headers(environ: dict) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key, value in environ.items():
        if key.startswith("HTTP_") and isinstance(value, str):
            headers[key[5:].lower().replace("_", "-")] = value
    if environ.get("CONTENT_LENGTH"):
        headers["content-length"] = str(environ["CONTENT_LENGTH"])
    if environ.get("CONTENT_TYPE"):
        headers["content-type"] = str(environ["CONTENT_TYPE"])
    return headers


class WSGIDecoyMiddleware:
    """PEP 3333 WSGI middleware for Flask, Django WSGI, Bottle, and Gunicorn."""

    def __init__(self, app, **options):
        self.app = app
        self._engine = _SyncDecoyEngine(**options)

    def __call__(self, environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        query_bytes = environ.get("QUERY_STRING", "").encode("latin-1")
        headers = _wsgi_headers(environ)
        body = b""
        if (
            method.upper() == "POST"
            and path == self._engine.path
            and self._engine.decoy.dungeon is not None
            and b"record=dungeon" in query_bytes
        ):
            wsgi_input = environ.get("wsgi.input")
            if wsgi_input is not None:
                body = wsgi_input.read(MAX_DUNGEON_BODY_BYTES + 1)
        result = self._engine.handle(
            method, path, query_bytes, headers, request_obj=environ, body=body
        )
        if result is None:
            return self.app(environ, start_response)
        status_code, body, content_length = result
        phrase = HTTPStatus(status_code).phrase
        response_headers = [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(content_length)),
            *HEADERS.items(),
        ]
        start_response(f"{status_code} {phrase}", response_headers)
        return [body]


def install_flask_decoy(app, **options):
    """Wrap a Flask application's WSGI callable with WSGIDecoyMiddleware."""
    app.wsgi_app = WSGIDecoyMiddleware(app.wsgi_app, **options)
    return app


def _django_headers(request) -> dict[str, str]:
    headers: dict[str, str] = {}
    meta = getattr(request, "META", None) or {}
    for key, value in meta.items():
        if key.startswith("HTTP_") and isinstance(value, str):
            headers[key[5:].lower().replace("_", "-")] = value
    if meta.get("CONTENT_LENGTH"):
        headers["content-length"] = str(meta["CONTENT_LENGTH"])
    if meta.get("CONTENT_TYPE"):
        headers["content-type"] = str(meta["CONTENT_TYPE"])
    req_headers = getattr(request, "headers", None)
    if req_headers is not None and hasattr(req_headers, "items"):
        for key, value in req_headers.items():
            headers[str(key).lower()] = str(value)
    return headers


def django_decoy_middleware(**options):
    """Return a Django-compatible middleware factory without importing Django at module load."""
    engine = _SyncDecoyEngine(**options)

    def middleware(get_response):
        def handle(request):
            method = getattr(request, "method", "GET")
            path = getattr(request, "path", "")
            meta = getattr(request, "META", None) or {}
            query_bytes = str(meta.get("QUERY_STRING", "")).encode("latin-1")
            headers = _django_headers(request)
            has_body = False
            raw_body = b""
            if method.upper() == "POST" and path == engine.path:
                body = getattr(request, "body", b"")
                if body:
                    has_body = True
                    raw_body = body
            result = engine.handle(
                method,
                path,
                query_bytes,
                headers,
                request_obj=request,
                has_body=has_body,
                body=raw_body,
            )
            if result is None:
                return get_response(request)
            status_code, body, _ = result
            from django.http import HttpResponse

            response = HttpResponse(
                body,
                status=status_code,
                content_type="application/json; charset=utf-8",
            )
            for key, value in HEADERS.items():
                response[key] = value
            return response

        return handle

    return middleware
