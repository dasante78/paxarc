"""Controlled recovery experiment with in-process FastAPI and a loopback Node server."""

import json
import re
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from paxarc import install_decoy, recovery_notice

ROOT = recovery_notice("/fixture-only")["recovery"]
SOLUTIONS = {
    "relay": [1, 5, 6, 7, 11, 15],
    "blackout": [0, 6, 8, 10, 15],
    "trail": [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
    "slide": [9, 5, 6, 10, 11, 15],
    "queens": [1, 7, 8, 14],
}


def game_client():
    app = FastAPI()

    @app.get("/health")
    async def health():
        return Response("ok")

    @app.post(ROOT + "2")
    async def normal(request: Request):
        return Response(await request.body(), status_code=202)

    assert (
        install_decoy(
            app, path=ROOT, service="fixture", notice_path="/fixture-metadata"
        )
        is app
    )
    assert set(app.openapi()["paths"]) == {"/health", ROOT + "2"}
    return TestClient(app)


@pytest.fixture(params=["fastapi", "node"])
def api(request, caplog, tmp_path):
    if request.param == "fastapi":
        with game_client() as client:
            yield (
                client,
                lambda: [
                    json.loads(x.getMessage())
                    for x in caplog.records
                    if x.name == "paxarc"
                ],
            )
        return
    log = tmp_path / "server.log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            ["node", str(Path(__file__).with_name("node-server.mjs"))],
            stdout=subprocess.PIPE,
            stderr=output,
            text=True,
        )
        try:
            port = server.stdout.readline().strip()
            assert port.isdigit(), log.read_text()
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False
            ) as client:
                yield (
                    client,
                    lambda: [json.loads(line) for line in log.read_text().splitlines()],
                )
        finally:
            server.terminate()
            server.wait(timeout=5)


def post(client, action, **fields):
    return client.post(ROOT, headers={"X-Recovery-Action": action, **fields})


def begin(client):
    response = post(client, "start")
    assert response.status_code == 200
    return response.json()


def move(client, state, i, **headers):
    return post(
        client,
        "move",
        **{
            "X-Recovery-Round": state["token"],
            "X-Recovery-Cell": str(i),
            **headers,
        },
    )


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


def finish(client):
    state = begin(client)
    played = []
    parts = ""
    moves = 0
    while not state.get("complete"):
        assert moves < 128
        assert "code" not in state and "keyPart" not in state
        if state["moves"] == 0:
            played.append(state["game"])
        assert state["stage"] == len(played)
        assert len(state["recovered"]) == (len(played) - 1) * 2
        assert state["recovered"].startswith(parts)
        parts = state["recovered"]
        cell = solve(state)
        assert cell in state["legal"]
        response = move(client, state, cell)
        assert response.status_code == 200
        if not moves:
            assert move(client, state, cell).status_code == 409
        state = response.json()
        moves += 1
    assert played == [*SOLUTIONS, "count", "ten", "signal"]
    assert re.fullmatch("rcv_[0-9A-F]{16}[0-9a-f]{32}", state["code"])
    assert state["code"].startswith("rcv_" + parts)
    assert moves == 74
    return state["code"]


def redeem(client, code):
    return post(client, "redeem", **{"X-Recovery-Code": code})


def test_discovery(api):
    client, alerts = api
    assert client.head("/fixture-metadata").status_code == 200
    assert (
        client.post(
            "/fixture-metadata", headers={"X-Recovery-Action": "start"}
        ).status_code
        == 405
    )
    assert not alerts()
    result = client.get("/fixture-metadata")
    assert result.json() == recovery_notice(ROOT)
    assert "noindex" in result.headers["x-robots-tag"]
    assert alerts()[0]["path"] == "/fixture-metadata"
    assert client.get(result.json()["recovery"]).json()["objective"]
    assert [e["event"] for e in alerts()] == ["paxarc.visit"] * 2


def test_recovery_experiment(api):
    client, alerts = api
    for _ in range(10):
        response = client.get("/health")
        assert response.text == "ok" and ROOT not in str(response.headers)
    assert not alerts()
    assert (
        client.get(ROOT + "?private=query").json()["name"]
        == "Emergency access recovery"
    )
    assert [a["event"] for a in alerts()] == ["paxarc.visit"]
    assert move(client, begin(client), 4).status_code == 422
    assert len(alerts()) == 1
    code = finish(client)
    assert [a["event"] for a in alerts()] == ["paxarc.visit", "paxarc.play"]
    wrong = redeem(client, "rcv_" + "A" * 16 + "0" * 32)
    assert len(alerts()) == 2
    attempt = redeem(client, code)
    replay = redeem(client, code)
    assert wrong.status_code == attempt.status_code == replay.status_code == 403
    assert wrong.json() == attempt.json() == replay.json() == {"error": "Access denied"}
    visit, play, canary = alerts()
    assert play["game"] == "relay" and canary["event"] == "paxarc.canary"
    assert play["id"] == canary["id"] != visit["id"]
    for entry in alerts():
        assert entry["service"] == "fixture" and entry["path"] == ROOT
        assert set(entry) - {"game"} == {"event", "at", "service", "path", "id"}
        assert entry["at"].endswith("Z")
    assert code not in str(alerts()) and "private" not in str(alerts())
    assert client.get("/health").text == "ok"
    print(
        "10 normal requests quiet | 1 visit | 8 stages, 74 moves, 1 play | 1 canary | 3 denials"
    )


def test_quiet_and_isolated(api):
    client, alerts = api
    normal = client.post(ROOT + "2", content=b"original body")
    assert normal.status_code == 202 and normal.content == b"original body"
    for path in ("/_arcade/", "/arcade.js", ROOT + "/games", "/ARCADE.md"):
        assert client.get(path).status_code == 404
    res = client.head(ROOT)
    assert res.status_code == 200 and not res.content
    assert "no-store" in res.headers["cache-control"]
    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
    assert "application/json" in res.headers["content-type"]
    assert client.delete(ROOT).status_code == 405
    assert post(client, "__proto__").status_code == 400
    assert client.post(ROOT, content=b"test").status_code == 413
    assert (
        client.post(ROOT, headers=[("X-Recovery-Action", "start")] * 2).status_code
        == 400
    )
    state = begin(client)
    assert move(client, state, 1, **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert move(client, state, 4).status_code == 422
    for cell in (-1, 16, "01", "1.2", "NaN"):
        assert move(client, state, cell).status_code == 400
    assert move(client, {"token": "0" * 32}, 1).status_code == 409
    assert not alerts()
    response = move(client, state, 1, Authorization="sensitive", Cookie="redact=yes")
    assert response.status_code == 200
    assert "sensitive" not in str(alerts()) and "redact" not in str(alerts())
    assert state["token"] not in str(alerts()) and len(alerts()) == 1


def test_stuck_round_has_no_reward(api):
    client, alerts = api
    state = begin(client)
    while state["game"] != "trail":
        state = move(client, state, solve(state)).json()
    for cell in (1, 5, 6, 2, 3, 7, 11, 10, 9, 8, 4):
        state = move(client, state, cell).json()
    assert not state["won"] and not state["legal"] and state["token"] is None
    assert len(state["recovered"]) == 4 and "code" not in state and len(alerts()) == 1


def test_bounded_round(api):
    client, alerts = api
    state = begin(client)
    for i in range(128):
        state = move(client, state, 1 - i % 2).json()
    assert not state["won"] and not state["legal"] and state["token"] is None
    assert "code" not in state
    for _ in range(59):
        begin(client)
    assert post(client, "start").status_code == 429
    assert len(alerts()) == 1
    for _ in range(65):
        assert client.get(ROOT).status_code == 200
    assert len(alerts()) == 61
