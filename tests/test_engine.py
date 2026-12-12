import json
from dataclasses import asdict

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from paxarc import Event, Policy, profile, protect
from paxarc.bench import run
from paxarc.profiles import available, parse
from paxarc.review import ChatModel, review


def setup(mode="monitor", **kwargs):
    app = FastAPI()

    @app.get("/{path}")
    def route(path):
        return Response(status_code=401 if path == "private" else 200)

    guard = protect(
        app,
        Policy(
            mode=mode, limit=2, failures=1, window=5, sensitive=("/other",), capacity=3
        ),
        **kwargs,
    )
    return TestClient(app), guard


@pytest.mark.parametrize("mode", ["monitor", "alert"])
def test_no_block(mode):
    c, g = setup(mode)
    assert c.get("/private").status_code == 401
    assert (
        c.get("/secret?key=never", headers={"Authorization": "never"}).status_code
        == 200
    )
    e = g.events[-1]
    assert e.action == "would_block"
    assert not any(s in str(asdict(e)) for s in ["secret", "never", "testclient"])


def test_expiration_rollback_and_routes():
    now = [1]
    c, g = setup("protect", clock=lambda: now[0])
    assert [c.get("/test").status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/test").headers["retry-after"] == "5"
    assert c.get("/other").status_code == 200
    now[0] += 5
    assert c.get("/private").status_code == 401
    assert c.get("/test").status_code == 429
    g.reset()
    assert g.events[-1].action == "reset"
    assert c.get("/test").status_code == 200


def test_identity_capacity_and_ownership():
    who = [0]
    c, g = setup(
        "protect",
        principal=lambda scope: who[0],
        denied=lambda scope: scope["path"] == "/denied",
    )
    assert c.get("/denied").status_code == 403
    for i in range(10):
        who[0] = i
        assert c.get("/ok").status_code == 200
    assert len(g._buckets) == 3


def test_invalid():
    for invalid in (0, -1, True, 100001):
        with pytest.raises(ValueError):
            Policy(limit=invalid)
    with pytest.raises(ValueError):
        ChatModel("http://example.com", "test")
    assert len(available()) == 8
    for name in available():
        assert Policy.from_profile(name).mode == "monitor"
    with pytest.raises(ValueError):
        parse(json.dumps(profile() | {"mode": "protect"}))


@pytest.mark.parametrize(
    "label,expected",
    [
        ("normal", "normal"),
        ("uncertain", "suspicious"),
        ("block", "unavailable"),
        (None, "unavailable"),
    ],
)
def test_advisory(label, expected):
    class Fake:
        def __init__(self, value):
            self.value = value

        def analyze(self, signals, prompt):
            assert "actor" not in signals and "route" not in signals
            if self.value is None:
                raise TimeoutError
            return self.value

    event = Event(1, "private", "/billing", 401, 2, 1, "auth_failure", "flag")
    assert (
        review(event, profile("hybrid"), fast=Fake(label), reasoning=Fake("suspicious"))
        == expected
    )


def test_bench():
    result = run()
    assert result == run()
    assert len(result["rows"]) == 12
    for row in result["rows"][:3]:
        assert (row["positive"], row["negative"]) == (300, 1000)
        assert 0 < row["false_flags"] < row["negative"]


@pytest.mark.parametrize("ollama", [True, False])
def test_chat_adapter(monkeypatch, ollama):
    import io

    import paxarc.review as mod

    class Transport:
        def open(self, req, timeout):
            assert timeout == 8 and json.loads(req.data)["stream"] is False
            msg = {"message": {"content": json.dumps({"label": "normal"})}}
            return io.BytesIO(
                json.dumps(msg if ollama else {"choices": [msg]}).encode()
            )

    monkeypatch.setattr(mod, "build_opener", lambda *args: Transport())
    assert (
        ChatModel("http://127.0.0.1/api/chat", "tiny", ollama=ollama).analyze(
            {}, "prompt"
        )
        == "normal"
    )


@pytest.mark.parametrize("enforce", [False, True])
def test_demo_viewer_survives_sign_in_limit(monkeypatch, tmp_path, enforce):
    import sys
    import uvicorn
    from paxarc.cli import main

    def exercise(app, **options):
        assert options["host"] == "127.0.0.1"
        with TestClient(app) as client:
            for _ in range(5):
                assert client.get("/private").status_code == 401
            assert client.get("/private").status_code == (429 if enforce else 401)
            viewer = client.get("/")
            assert viewer.status_code == 200
            last = viewer.json()["recent"][-1]
            assert last["reason"] == "auth_limit"
            assert last["action"] == ("block" if enforce else "would_block")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(uvicorn, "run", exercise)
    monkeypatch.setattr(
        sys, "argv", ["paxarc", "demo"] + (["--protect"] if enforce else [])
    )
    main()
