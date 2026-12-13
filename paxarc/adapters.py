"""Framework adapters. Importing Paxarc requires no web framework."""

from http import HTTPStatus

from .engine import Guard, Middleware, block_status


def wrap_asgi(app, policy=None, **options):
    """Return an ASGI application with its guard available as .guard."""
    return Middleware(app, Guard(policy, **options))


def _wsgi_scope(environ):
    # WSGI represents URL bytes as Latin-1 text. Match decoded UTF-8 paths.
    path = environ.get("PATH_INFO", "").encode("latin-1").decode("utf-8", "replace")
    peer = environ.get("REMOTE_ADDR")
    return {
        "type": "http",
        "method": environ["REQUEST_METHOD"],
        "path": path,
        "client": (peer, None) if peer else None,
        "state": environ.get("paxarc.state", {}),
    }


class _WSGIMiddleware:
    def __init__(self, app, guard):
        self.app, self.guard = app, guard

    def __call__(self, environ, start_response):
        guard = self.guard
        scope = _wsgi_scope(environ)
        decision = guard.begin(scope)
        reason, retry = decision[-2:]
        if reason != "normal" and guard.policy.mode == "protect":
            status = block_status(reason, retry)
            headers = [("Cache-Control", "no-store"), ("Content-Length", "0")]
            if retry:
                headers.append(("Retry-After", str(retry)))
            guard.record(*decision, True, status, scope=scope)
            start_response(f"{status} {HTTPStatus(status).phrase}", headers)
            return [b""]

        recorded = False

        def observe(status, headers, exc_info=None):
            nonlocal recorded
            if exc_info is None:
                write = start_response(status, headers)
            else:
                write = start_response(status, headers, exc_info)
            # A server may accept a second start_response during error recovery.
            if not recorded:
                recorded = True
                guard.record(*decision, False, int(status[:3]), scope=scope)
            return write

        # Preserve deferred start_response, server file wrappers and close().
        return self.app(environ, observe)


def wrap_wsgi(app, policy=None, **options):
    """Return a WSGI application with its guard available as .guard."""
    return _WSGIMiddleware(app, Guard(policy, **options))


def install_flask(app, policy=None, **options):
    """Install once during Flask application setup and return the guard."""
    if isinstance(app.wsgi_app, _WSGIMiddleware):
        raise TypeError("Paxarc is already installed on this Flask app")
    app.wsgi_app = wrap_wsgi(app.wsgi_app, policy, **options)
    return app.wsgi_app.guard
