import subprocess
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from paxarc import Policy
from paxarc.adapters import install_flask, wrap_wsgi


def test_starlette_app():
    from examples.starlette_app import app, guard

    with TestClient(app) as client:
        assert client.get("/").json() == {"mode": "monitor"}
        assert client.get("/private").status_code == 401
    assert guard.events[-1].reason == "auth_failure"


def test_django_apps():
    # The standalone example configures process-wide Django settings.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio
import httpx
from examples.django_app import app, wsgi_app
async def check_asgi():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://testserver") as client:
        assert (await client.get("/")).json() == {"mode": "monitor"}
        assert (await client.get("/private")).status_code == 401
asyncio.run(check_asgi())
with httpx.Client(transport=httpx.WSGITransport(app=wsgi_app),
                  base_url="http://testserver") as client:
    assert client.get("/private").status_code == 401
for application in (app, wsgi_app):
    assert application.guard.events[-1].reason == "auth_failure"
""",
        ],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=20,
    )


def test_flask_monitor():
    from examples.flask_app import app, guard

    with pytest.raises(TypeError, match="already installed"):
        install_flask(app)
    with app.test_client() as client:
        for _ in range(guard.policy.failures + 1):
            assert client.get("/private").status_code == 401
        assert guard.events[-1].action == "would_block"
        assert client.get("/").json == {"mode": "monitor"}


def test_flask_protect():
    from flask import Flask

    app = Flask(__name__)
    calls = []

    @app.get("/café")
    def index():
        calls.append(1)
        return "", 401

    policy = Policy(mode="protect", failures=1, sensitive=("/café",))
    guard = install_flask(app, policy, clock=lambda: 1)
    client = app.test_client()
    assert client.get("/café").status_code == 401
    blocked = client.get("/café")
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == str(policy.window)
    assert blocked.headers["Cache-Control"] == "no-store"
    assert blocked.data == b""
    assert guard.events[-1].route == "/café"
    assert guard.events[-1].failures == 1
    assert calls == [1]


def test_wsgi_trusted_state():
    from flask import Flask

    seen = []

    def principal(scope):
        seen.append(scope)
        return scope["state"]["user_id"]

    app = Flask(__name__)
    guard = install_flask(
        app,
        Policy(mode="protect", limit=1),
        principal=principal,
        denied=lambda scope: scope["state"]["denied"],
    )

    def request(uid, denied=False):
        return app.test_client().get(
            "/missing?token=private",
            headers={"Authorization": "private", "X-Forwarded-For": "private"},
            environ_overrides={"paxarc.state": {"user_id": uid, "denied": denied}},
        )

    blocked = request("first", True)
    assert blocked.status_code == 403 and blocked.data == b""
    assert "Retry-After" not in blocked.headers
    assert blocked.headers["Cache-Control"] == "no-store"
    assert guard.events[-1].failures == 0
    assert request("first").status_code == 429
    assert request("second").status_code == 404
    assert "private" not in repr(seen)
    assert all(s not in repr(guard.events) for s in ("first", "second", "private"))


def test_wsgi_lazy_response_and_close():
    closed = []

    def stream(environ, start_response):
        try:
            assert start_response("200 OK", []) is write
            yield b"first"
            yield b"second"
        finally:
            closed.append(True)

    def write(data):
        pass

    wrapped = wrap_wsgi(stream)
    result = wrapped({"REQUEST_METHOD": "GET"}, lambda status, headers: write)
    assert not wrapped.guard.events
    assert next(result) == b"first"
    assert wrapped.guard.events[-1].status == 200
    result.close()
    assert closed == [True]
