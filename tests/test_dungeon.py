"""Tests for prize_decoy_key, engagement metrics, and stateful dungeon decoy."""

import io
import json
import logging
from pathlib import Path

import jsonschema
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paxarc import DecoyKey, Extensions, WSGIDecoyMiddleware, install_decoy
from paxarc.dungeon import MAX_DUNGEON_SESSIONS

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "paxarc/ui/event-v1.schema.json").read_text())

# Exact paths from (0,0) to S on floors 1 & 2, and to V on floor 3
FLOOR_1_PATH = ["south", "south", "south", "south", "east", "east", "east"]
FLOOR_2_PATH = ["south", "south", "east", "south", "south", "west"]
FLOOR_3_PATH = ["south", "south", "south", "south", "east", "east", "east"]

SOLUTIONS = {
    "relay": [1, 5, 6, 7, 11, 15],
    "blackout": [0, 6, 8, 10, 15],
    "trail": [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
    "slide": [9, 5, 6, 10, 11, 15],
    "queens": [1, 7, 8, 14],
}


def _solve_move(state: dict) -> int:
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


def _complete_puzzles(client: TestClient, path: str):
    res = client.post(path, headers={"X-Recovery-Action": "start"})
    assert res.status_code == 200
    data = res.json()
    total_moves = 0
    while not data.get("complete"):
        cell = _solve_move(data)
        res = client.post(
            path,
            headers={
                "X-Recovery-Action": "move",
                "X-Recovery-Round": data["token"],
                "X-Recovery-Cell": str(cell),
            },
        )
        assert res.status_code == 200
        data = res.json()
        total_moves += 1
    assert data["complete"] is True
    return data, total_moves


def _log_records(caplog):
    records = []
    for rec in caplog.records:
        if rec.name == "paxarc":
            try:
                records.append(json.loads(rec.getMessage()))
            except json.JSONDecodeError:
                pass
    return records


def test_default_off_and_validation():
    app = FastAPI()
    install_decoy(app, service="svc", path="/decoy", decoy_files=True)
    client = TestClient(app)

    root = client.get("/decoy").json()
    assert "dungeon" not in root.get("links", {})
    files = client.get("/decoy?record=files").json()
    assert "dungeon" not in files["links"]
    assert client.get("/decoy?record=dungeon").status_code == 404
    assert (
        client.post(
            "/decoy?record=dungeon",
            content=json.dumps({"session": "0" * 32, "action": "search"}),
        ).status_code
        == 413
    )

    with pytest.raises(ValueError, match="prize_decoy_key requires decoy_key"):
        install_decoy(FastAPI(), service="svc", path="/d1", prize_decoy_key=True)
    with pytest.raises(TypeError, match="prize_decoy_key must be a boolean"):
        install_decoy(FastAPI(), service="svc", path="/d2", prize_decoy_key="yes")
    with pytest.raises(ValueError, match="dungeon_endless requires dungeon=True"):
        install_decoy(FastAPI(), service="svc", path="/d3", dungeon_endless=True)
    with pytest.raises(TypeError, match="dungeon and dungeon_endless must be booleans"):
        install_decoy(FastAPI(), service="svc", path="/d4", dungeon=1)


def test_prize_decoy_key_and_metrics_schema(caplog):
    caplog.set_level(logging.WARNING, logger="paxarc")
    received = []
    ext = Extensions(service="orders-api").destination("mem", received.append)
    marker = DecoyKey(service="orders-api", seed="ab" * 32, extensions=ext)

    app = FastAPI()
    install_decoy(
        app,
        service="orders-api",
        path="/maint",
        completion_alerts=True,
        decoy_key=marker,
        prize_decoy_key=True,
        extensions=ext,
    )
    client = TestClient(app)

    completion, total_moves = _complete_puzzles(client, "/maint")
    assert completion["maintenance_api_key"] == marker.value
    assert "X-API-Key" in completion["maintenance_api_key_hint"]
    assert completion["code"].startswith("rcv_")

    # Redeem code still returns 403 and emits paxarc.canary with metrics
    redeem = client.post(
        "/maint",
        headers={
            "X-Recovery-Action": "redeem",
            "X-Recovery-Code": completion["code"],
        },
    )
    assert redeem.status_code == 403
    assert redeem.json() == {"error": "Access denied"}

    # Submitting the prize key to rejected-auth observer triggers paxarc.decoy_key without leaking value
    marker.observe_rejected(completion["maintenance_api_key"])
    assert ext.flush(2)

    logs = _log_records(caplog)
    assert marker.value not in caplog.text
    complete_evt = next(e for e in logs if e["event"] == "paxarc.complete")
    canary_evt = next(e for e in logs if e["event"] == "paxarc.canary")
    key_evt = next(e for e in logs if e["event"] == "paxarc.decoy_key")
    assert complete_evt["moves_count"] == total_moves
    assert complete_evt["elapsed_seconds"] >= 0
    assert canary_evt["moves_count"] == total_moves
    assert canary_evt["elapsed_seconds"] >= 0
    assert key_evt["resource"] == "maintenance"

    # Every v1 extension event validates strictly against event-v1.schema.json
    assert len(received) >= 4
    for event in received:
        jsonschema.validate(event, SCHEMA)
        assert marker.value not in json.dumps(event)
    ext_complete = next(e for e in received if e["type"] == "paxarc.complete")
    assert ext_complete["evidence"]["moves_count"] == total_moves
    assert ext_complete["evidence"]["elapsed_seconds"] >= 0


def test_dungeon_navigation_prize_throttling_and_eviction(caplog):
    caplog.set_level(logging.WARNING, logger="paxarc")
    received = []
    ext = Extensions(service="vault-api").destination("mem", received.append)
    marker = DecoyKey(service="vault-api", seed="cd" * 32, extensions=ext)

    app = FastAPI()
    install_decoy(
        app,
        service="vault-api",
        path="/maint",
        decoy_files=True,
        decoy_key=marker,
        prize_decoy_key=True,
        dungeon=True,
        extensions=ext,
    )
    client = TestClient(app)

    # Linked in root and files index
    root = client.get("/maint").json()
    assert root["links"]["dungeon"] == "/maint?record=dungeon"
    files = client.get("/maint?record=files").json()
    assert files["links"]["dungeon"] == "/maint?record=dungeon"

    # HEAD is quiet
    before = len(_log_records(caplog))
    assert client.head("/maint?record=dungeon").status_code == 200
    assert len(_log_records(caplog)) == before

    # Start dungeon session
    start_res = client.get("/maint?record=dungeon")
    assert start_res.status_code == 200
    assert len(start_res.content) < 2048
    view = start_res.json()
    session_id = view["session"]
    assert view["floor"] == 1
    assert view["position"] == [0, 0]
    assert "@" in view["map"]
    assert "search" in view["moves"]

    # Blocked move returns 422
    blocked = client.post(
        "/maint?record=dungeon",
        json={"session": session_id, "action": "north"},
    )
    assert blocked.status_code == 422

    # Oversized body returns 413
    big = client.post(
        "/maint?record=dungeon",
        content="x" * 600,
    )
    assert big.status_code == 413

    # Navigate floors 1 -> 2 -> 3 -> vault
    for action in FLOOR_1_PATH:
        r = client.post(
            "/maint?record=dungeon",
            json={"session": session_id, "action": action},
        )
        assert r.status_code == 200
        assert len(r.content) < 2048
    assert r.json()["floor"] == 2

    for action in FLOOR_2_PATH:
        r = client.post(
            "/maint?record=dungeon",
            json={"session": session_id, "action": action},
        )
        assert r.status_code == 200
    assert r.json()["floor"] == 3

    for action in FLOOR_3_PATH:
        r = client.post(
            "/maint?record=dungeon",
            json={"session": session_id, "action": action},
        )
        assert r.status_code == 200
    done = r.json()
    expected_moves = len(FLOOR_1_PATH) + len(FLOOR_2_PATH) + len(FLOOR_3_PATH)
    assert done["complete"] is True
    assert done["moves_count"] == expected_moves
    assert done["elapsed_seconds"] >= 0
    assert done["maintenance_api_key"] == marker.value
    assert done["code"].startswith("rcv_")

    # Redeem dungeon code -> 403 and paxarc.canary with metrics
    redeem = client.post(
        "/maint",
        headers={"X-Recovery-Action": "redeem", "X-Recovery-Code": done["code"]},
    )
    assert redeem.status_code == 403

    # Verify throttled alerts: start (0), floor 2 (7), move 10, floor 3 (13), complete (20) = 5 alerts (not 21!)
    assert ext.flush(2)
    dungeon_logs = [
        e for e in _log_records(caplog) if e["event"] == "paxarc.labyrinth" and e.get("resource") == "dungeon"
    ]
    assert len(dungeon_logs) == 5
    assert [e["moves_count"] for e in dungeon_logs] == [0, 7, 10, 13, 20]
    assert marker.value not in caplog.text
    for event in received:
        jsonschema.validate(event, SCHEMA)

    # Bounded session eviction (> 256 sessions evicts oldest)
    first = client.get("/maint?record=dungeon").json()["session"]
    for _ in range(MAX_DUNGEON_SESSIONS):
        assert client.get("/maint?record=dungeon").status_code == 200
    evicted = client.post(
        "/maint?record=dungeon",
        json={"session": first, "action": "search"},
    )
    assert evicted.status_code == 409


def test_dungeon_endless_has_no_exit_on_floor_3():
    app = FastAPI()
    install_decoy(
        app,
        service="trap-api",
        path="/maint",
        dungeon=True,
        dungeon_endless=True,
    )
    client = TestClient(app)

    session_id = client.get("/maint?record=dungeon").json()["session"]
    for action in FLOOR_1_PATH + FLOOR_2_PATH:
        r = client.post(
            "/maint?record=dungeon",
            json={"session": session_id, "action": action},
        )
        assert r.status_code == 200
    floor3 = r.json()
    assert floor3["floor"] == 3
    assert "V" not in floor3["map"]

    # Walk to (3, 4) where V would normally be -> still no exit!
    for action in FLOOR_3_PATH:
        r = client.post(
            "/maint?record=dungeon",
            json={"session": session_id, "action": action},
        )
        assert r.status_code == 200
        assert "complete" not in r.json()

    # Searching repeatedly never exits and keeps incrementing moves_count
    clues = set()
    for i in range(6):
        r = client.post(
            "/maint?record=dungeon",
            json={"session": session_id, "action": "search"},
        )
        assert r.status_code == 200
        body = r.json()
        assert "complete" not in body
        assert body["moves_count"] == len(FLOOR_1_PATH) + len(FLOOR_2_PATH) + len(FLOOR_3_PATH) + i + 1
        clues.add(body["description"])
    assert len(clues) >= 2


def test_wsgi_dungeon_support():
    def inner(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]

    mw = WSGIDecoyMiddleware(inner, service="wsgi-svc", path="/maint", dungeon=True)

    def call(method, path, query="", body=b""):
        status_holder = {}

        def start_response(status, headers):
            status_holder["status"] = int(status.split(" ", 1)[0])

        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(body)) if body else "",
            "wsgi.input": io.BytesIO(body),
        }
        chunks = mw(environ, start_response)
        return status_holder["status"], json.loads(b"".join(chunks))

    code, start_view = call("GET", "/maint", "record=dungeon")
    assert code == 200
    assert start_view["floor"] == 1
    payload = json.dumps({"session": start_view["session"], "action": "south"}).encode()
    code, step_view = call("POST", "/maint", "record=dungeon", payload)
    assert code == 200
    assert step_view["position"] == [0, 1]
    assert step_view["moves_count"] == 1
