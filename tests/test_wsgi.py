"""Tests for PEP 3333 WSGI, Flask, and Django middleware adapters."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import sys
import time
import types
from wsgiref.util import setup_testing_defaults

import pytest

from paxarc import (
    DecoyKey,
    WSGIDecoyMiddleware,
    django_decoy_middleware,
    install_flask_decoy,
)

PATH = "/fixture-recovery"
NOTICE = "/fixture-notice"
GHOSTS = ("/legacy/v1/export", "/legacy/v1/admin")
SOLUTIONS = {
    "relay": [1, 5, 6, 7, 11, 15],
    "blackout": [0, 6, 8, 10, 15],
    "trail": [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
    "slide": [9, 5, 6, 10, 11, 15],
    "queens": [1, 7, 8, 14],
}


def solve(state):
    game, board = state["game"], state["board"]
    if game == "signal":
        return next(i for i, v in enumerate(board) if board.count(v) == 1)
    if game == "count":
        return board.index(str(state["moves"] + 1))
    if game == "ten":
        j = state["picked"]
        if j is None:
            return state["legal"][0]
        return next(
            i for i in state["legal"] if i != j and int(board[i]) + int(board[j]) == 10
        )
    return SOLUTIONS[game][state["moves"]]


def make_base_wsgi():
    def app(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/health":
            start_response("200 OK", [("Content-Type", "text/plain"), ("X-App", "wsgi")])
            return [b"ok"]
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"not-found"]

    return app


def wsgi_call(app, method="GET", path="/", query="", headers=None, body=b""):
    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "wsgi.input": BytesIO(body),
    }
    if body:
        environ["CONTENT_LENGTH"] = str(len(body))
    for k, v in (headers or {}).items():
        key = k.upper().replace("-", "_")
        if key in ("CONTENT_LENGTH", "CONTENT_TYPE"):
            environ[key] = v
        else:
            environ["HTTP_" + key] = v
    setup_testing_defaults(environ)
    captured = {}

    def start_response(status, response_headers, exc_info=None):
        captured["status"] = int(status.split(" ", 1)[0])
        captured["headers"] = {k.lower(): v for k, v in response_headers}

    chunks = b"".join(app(environ, start_response))
    return captured["status"], captured["headers"], chunks


def test_wsgi_passthrough_notice_and_full_puzzle(caplog):
    caplog.set_level("WARNING", logger="paxarc")
    app = WSGIDecoyMiddleware(
        make_base_wsgi(),
        service="fixture",
        path=PATH,
        notice_path=NOTICE,
        completion_alerts=True,
    )

    # Normal passthrough
    status, headers, body = wsgi_call(app, "GET", "/health")
    assert status == 200
    assert body == b"ok"
    assert headers["x-app"] == "wsgi"

    # Notice route
    status, headers, body = wsgi_call(app, "GET", NOTICE)
    assert status == 200
    assert headers["cache-control"] == "private, no-store"
    assert headers["x-robots-tag"] == "noindex, nofollow"
    assert json.loads(body)["recovery"] == PATH

    # Notice rejects POST
    status, _, _ = wsgi_call(app, "POST", NOTICE)
    assert status == 405

    # Decoy GET instructions
    status, _, body = wsgi_call(app, "GET", PATH)
    assert status == 200
    assert json.loads(body)["name"] == "Emergency access recovery"

    # Decoy POST rejects non-empty body
    status, _, _ = wsgi_call(
        app, "POST", PATH, headers={"X-Recovery-Action": "start"}, body=b"payload"
    )
    assert status == 413

    # Full 8-stage puzzle completion + 403 redeem
    status, _, body = wsgi_call(
        app, "POST", PATH, headers={"X-Recovery-Action": "start"}
    )
    assert status == 200
    state = json.loads(body)
    moves = 0
    while not state.get("complete"):
        assert moves < 128
        cell = solve(state)
        status, _, body = wsgi_call(
            app,
            "POST",
            PATH,
            headers={
                "X-Recovery-Action": "move",
                "X-Recovery-Round": state["token"],
                "X-Recovery-Cell": str(cell),
            },
        )
        assert status == 200
        state = json.loads(body)
        moves += 1

    assert state["complete"] is True
    code = state["code"]
    status, _, body = wsgi_call(
        app,
        "POST",
        PATH,
        headers={"X-Recovery-Action": "redeem", "X-Recovery-Code": code},
    )
    assert status == 403
    assert json.loads(body) == {"error": "Access denied"}

    events = [json.loads(r.getMessage())["event"] for r in caplog.records if r.name == "paxarc"]
    assert "paxarc.visit" in events
    assert "paxarc.play" in events
    assert "paxarc.complete" in events
    assert "paxarc.canary" in events


def test_wsgi_decoy_files_env_key_tree_and_ghosts(caplog):
    caplog.set_level("WARNING", logger="paxarc")
    key = DecoyKey(service="fixture", seed="de" * 32)
    app = WSGIDecoyMiddleware(
        make_base_wsgi(),
        service="fixture",
        path=PATH,
        notice_path=NOTICE,
        decoy_files=True,
        decoy_env=True,
        recursive_tree=True,
        decoy_key=key,
        ghost_paths=GHOSTS,
        timelines=True,
    )

    # decoy_files
    status, _, body = wsgi_call(app, "GET", PATH, query="record=config.json")
    assert status == 200
    assert json.loads(body)["api_key"] == key.value

    # decoy_env with embedded DecoyKey
    status, _, body = wsgi_call(app, "GET", PATH, query="record=.env")
    assert status == 200
    env_data = json.loads(body)
    assert env_data["format"] == "dotenv"
    assert f"MAINTENANCE_API_KEY={key.value}" in env_data["content"]
    assert env_data["data"]["MAINTENANCE_API_KEY"] == key.value

    status, _, body = wsgi_call(app, "GET", PATH, query="record=credentials.json")
    assert status == 200
    assert json.loads(body)["api_key"] == key.value

    # recursive_tree
    status, _, body = wsgi_call(app, "GET", PATH, query="record=tree")
    assert status == 200
    tree = json.loads(body)
    assert tree["depth"] == 0
    assert tree["max_depth"] == 12
    child_url = next(iter(tree["links"].values()))
    _, child_query = child_url.split("?", 1)
    status, _, body = wsgi_call(app, "GET", PATH, query=child_query)
    assert status == 200
    assert json.loads(body)["depth"] == 1

    # ghost_paths
    status, _, _ = wsgi_call(app, "GET", GHOSTS[0])
    assert status == 410
    status, _, _ = wsgi_call(app, "POST", GHOSTS[1])
    assert status == 410
    status, _, body = wsgi_call(app, "HEAD", GHOSTS[0])
    assert status == 410
    assert body == b""

    events = [json.loads(r.getMessage())["event"] for r in caplog.records if r.name == "paxarc"]
    assert "paxarc.file" in events
    assert "paxarc.labyrinth" in events
    assert "paxarc.ghost" in events
    assert "paxarc.ghost_action" in events


def test_wsgi_file_probe_alerts_and_tarpit_concurrency(caplog):
    caplog.set_level("WARNING", logger="paxarc")
    app = WSGIDecoyMiddleware(
        make_base_wsgi(),
        service="fixture",
        path=PATH,
        notice_path=NOTICE,
        ghost_paths=(GHOSTS[0],),
        file_probe_alerts=True,
        tarpit_seconds=0.08,
        tarpit_max_concurrent=2,
    )

    def timed(path):
        start = time.monotonic()
        status, _, _ = wsgi_call(app, "GET", path)
        return status, time.monotonic() - start

    # Normal route is not delayed
    status, elapsed = timed("/health")
    assert status == 200
    assert elapsed < 0.04

    # 3 concurrent decoy requests with max_concurrent=2: 1 falls back immediately, 2 sleep
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(timed, [PATH, NOTICE, GHOSTS[0]]))
    times = sorted(r[1] for r in results)
    assert times[0] < 0.04, f"expected immediate fallback, got {times}"
    assert times[1] >= 0.06 and times[2] >= 0.06, f"expected delayed requests, got {times}"

    # Watched file probe triggers paxarc.file_probe, delays, and still passes through to host app (404)
    status, elapsed = timed("/.env")
    assert status == 404
    assert elapsed >= 0.06
    probe_events = [
        json.loads(r.getMessage())
        for r in caplog.records
        if r.name == "paxarc" and json.loads(r.getMessage())["event"] == "paxarc.file_probe"
    ]
    assert len(probe_events) == 1
    assert probe_events[0]["resource"] == "environment"


def test_install_flask_decoy_wraps_wsgi_app():
    class FakeFlask:
        def __init__(self):
            self.wsgi_app = make_base_wsgi()

    flask_app = FakeFlask()
    returned = install_flask_decoy(flask_app, service="fixture", path=PATH, notice_path=NOTICE)
    assert returned is flask_app
    assert isinstance(flask_app.wsgi_app, WSGIDecoyMiddleware)

    status, _, body = wsgi_call(flask_app.wsgi_app, "GET", NOTICE)
    assert status == 200
    assert json.loads(body)["recovery"] == PATH

    status, _, body = wsgi_call(flask_app.wsgi_app, "GET", "/health")
    assert status == 200
    assert body == b"ok"


def test_django_decoy_middleware(monkeypatch, caplog):
    caplog.set_level("WARNING", logger="paxarc")

    class FakeHttpResponse:
        def __init__(self, content=b"", status=200, content_type=None):
            self.content = content if isinstance(content, bytes) else content.encode("utf-8")
            self.status_code = status
            self.headers = {}
            if content_type:
                self.headers["Content-Type"] = content_type

        def __setitem__(self, key, value):
            self.headers[key] = value

        def __getitem__(self, key):
            return self.headers[key]

    fake_django = types.ModuleType("django")
    fake_django_http = types.ModuleType("django.http")
    fake_django_http.HttpResponse = FakeHttpResponse
    monkeypatch.setitem(sys.modules, "django", fake_django)
    monkeypatch.setitem(sys.modules, "django.http", fake_django_http)

    class FakeRequest:
        def __init__(self, method, path, query="", headers=None, body=b""):
            self.method = method
            self.path = path
            self.META = {"QUERY_STRING": query}
            self.headers = headers or {}
            self.body = body

    key = DecoyKey(service="fixture", seed="ef" * 32)
    factory = django_decoy_middleware(
        service="fixture",
        path=PATH,
        notice_path=NOTICE,
        decoy_env=True,
        decoy_key=key,
        file_probe_alerts=True,
    )

    def get_response(req):
        return FakeHttpResponse(f"django:{req.path}", status=200)

    mw = factory(get_response)

    # Normal passthrough
    res = mw(FakeRequest("GET", "/orders"))
    assert res.status_code == 200
    assert res.content == b"django:/orders"

    # Notice route
    res = mw(FakeRequest("GET", NOTICE))
    assert res.status_code == 200
    assert res["Cache-Control"] == "private, no-store"
    assert json.loads(res.content)["recovery"] == PATH

    # Decoy env record with DecoyKey
    res = mw(FakeRequest("GET", PATH, query="record=.env"))
    assert res.status_code == 200
    assert json.loads(res.content)["data"]["MAINTENANCE_API_KEY"] == key.value

    # Non-empty body rejected on POST
    res = mw(
        FakeRequest("POST", PATH, headers={"X-Recovery-Action": "start"}, body=b"abc")
    )
    assert res.status_code == 413

    # Start puzzle
    res = mw(FakeRequest("POST", PATH, headers={"X-Recovery-Action": "start"}))
    assert res.status_code == 200
    assert "token" in json.loads(res.content)

    # Watched file probe still falls through to Django get_response
    res = mw(FakeRequest("GET", "/.git/config"))
    assert res.status_code == 200
    assert res.content == b"django:/.git/config"
    assert any(
        json.loads(r.getMessage()).get("event") == "paxarc.file_probe"
        for r in caplog.records
        if r.name == "paxarc"
    )
