import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import paxarc
from paxarc import Alerts, protect


def test_namespaces():
    app = protect(FastAPI(), path="/puzzles/one")
    assert TestClient(app).get("/puzzles/one/").status_code == 200
    with pytest.raises(ValueError):
        protect(app, path="/puzzles/one")
    for path in ("/", "/../x", "abc", "/x?y", "//example"):
        with pytest.raises(ValueError):
            protect(app, path=path)
    for url in ("http://example.test", "https://a:b@example.test", "https:///"):
        with pytest.raises(ValueError):
            protect(app, webhook=url)
    app = FastAPI()
    app.get("/{path:path}")(lambda: "fallback")
    with pytest.raises(ValueError):
        protect(app)


def test_expiration_and_capacity(monkeypatch):
    now = MagicMock()
    monkeypatch.setattr(paxarc, "time", now)
    with TestClient(protect(FastAPI())) as client:
        for n in range(257):
            now.monotonic.return_value = n
            r = client.post("/_arcade/start", headers={"X-Arcade-Game": "relay"})
            assert r.status_code == (200 if n < 256 else 429)
            if n == 0:
                token = r.json()["token"]
        now.monotonic.return_value = 600
        headers = {"X-Arcade-Token": token, "X-Arcade-Cell": "1"}
        assert client.post("/_arcade/move", headers=headers).status_code == 409
        assert (
            client.post(
                "/_arcade/start", headers={"X-Arcade-Game": "relay"}
            ).status_code
            == 200
        )


def test_racing_moves(caplog):
    with TestClient(protect(FastAPI())) as client:
        r = client.post("/_arcade/start", headers={"X-Arcade-Game": "relay"})
        headers = {"X-Arcade-Token": r.json()["token"], "X-Arcade-Cell": "1"}
        with ThreadPoolExecutor(max_workers=4) as pool:
            codes = list(
                pool.map(
                    lambda _: client.post("/_arcade/move", headers=headers).status_code,
                    range(4),
                )
            )
    assert sorted(codes) == [200, 409, 409, 409]
    assert caplog.text.count("paxarc.play") == 1


def test_webhook(monkeypatch, caplog):
    conn = MagicMock()
    monkeypatch.setattr("http.client.HTTPSConnection", conn)
    sink = Alerts("test", "https://example.test/private")
    conn.return_value.getresponse.return_value.__enter__.return_value.status = 302
    sink.first_move("relay")
    # Take both slots to join the delivery thread without sleeping.
    assert sink.slots.acquire(timeout=2) and sink.slots.acquire(timeout=2)
    sink.first_move("slide")
    conn.assert_called_once_with("example.test", None, timeout=3)
    method, path, body, _ = conn.return_value.request.call_args.args
    assert (
        method == "POST" and path == "/private" and json.loads(body)["game"] == "relay"
    )
    assert "rejected" in caplog.text and "busy" in caplog.text
    assert "private" not in caplog.text
