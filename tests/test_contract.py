"""Play through the public HTTP contract against both real adapters."""

import json
import re
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from paxarc import protect

ROOT = "/_arcade/"
SOLUTIONS = {
    "relay": [1, 5, 6, 7, 11, 15],
    "blackout": [0, 6, 8, 10, 15],
    "trail": [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
    "slide": [9, 5, 6, 10, 11, 15],
    "queens": [1, 7, 8, 14],
}


def game_client():
    app = FastAPI()

    @app.post("/_arcade2")
    async def normal(request: Request):
        return Response(await request.body(), status_code=202)

    assert protect(app, repo="test/fixture") is app
    assert set(app.openapi()["paths"]) == {"/_arcade2"}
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


def begin(client, game):
    response = client.post(ROOT + "start", headers={"X-Arcade-Game": game})
    assert response.status_code == 200
    return response.json()


def move(client, state, i, **headers):
    return client.post(
        ROOT + "move",
        headers={
            "X-Arcade-Token": state["token"],
            "X-Arcade-Cell": str(i),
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


def test_all_games(api):
    client, alerts = api
    games = client.get(ROOT + "games").json()
    assert set(games) == set(SOLUTIONS) | {"ten", "count", "signal"}
    card = (Path(__file__).parents[1] / "ARCADE.md").read_text()
    assert list(games) == re.findall(r"/#([a-z]+)\)", card)
    assert "keyPart" not in str(games)
    parts = []
    for n, game in enumerate(games):
        state = begin(client, game)
        assert state["moves"] == 0 and len(alerts()) == n
        for step in range(16):
            assert "keyPart" not in state
            i = solve(state)
            assert i in state["legal"]
            result = move(client, state, i)
            assert result.status_code == 200
            if step == 0:
                assert move(client, state, i).status_code == 409
            state = result.json()
            assert state["moves"] == step + 1
            if state["won"]:
                break
        assert state["won"] and state["token"] is None and state["legal"] == []
        assert re.fullmatch("[0-9A-F]{2}", state["keyPart"])
        parts.append(state["keyPart"])
        assert len(alerts()) == n + 1
        alert = alerts()[-1]
        assert set(alert) == {"event", "repo", "game", "at"}
        assert alert["event"] == "paxarc.play" and alert["repo"] == "test/fixture"
        assert alert["game"] == game and alert["at"].endswith("Z")
    assert re.fullmatch("DEMO-[0-9A-F]{16}", "DEMO-" + "".join(parts))


def test_stuck_round_has_no_reward(api):
    client, alerts = api
    page = client.get(ROOT).text
    assert "Recover the sandbox API key" in page
    assert "keyPart" in page and not alerts()
    state = begin(client, "trail")
    for cell in (1, 5, 6, 2, 3, 7, 11, 10, 9, 8, 4):
        state = move(client, state, cell).json()
    assert not state["won"] and not state["legal"] and state["token"] is None
    assert "keyPart" not in state and len(alerts()) == 1


def test_quiet_and_isolated(api):
    client, alerts = api
    for name in ("", "arcade.js", "arcade.css", "games"):
        res = client.get(ROOT + name)
        assert res.status_code == 200 and "no-store" in res.headers["cache-control"]
        assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
    normal = client.post("/_arcade2", content=b"original body")
    assert normal.status_code == 202 and normal.content == b"original body"
    assert client.get(ROOT + "unknown").status_code == 404
    assert client.get(ROOT + "move").status_code == 405
    assert (
        client.post(ROOT + "start", headers={"X-Arcade-Game": "__proto__"}).status_code
        == 400
    )
    assert client.post(ROOT + "start", content=b"test").status_code == 413
    state = begin(client, "relay")
    assert move(client, state, 1, **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert move(client, state, 4).status_code == 422
    for cell in (-1, 16, "01", "1.2", "NaN"):
        assert move(client, state, cell).status_code == 400
    assert move(client, {"token": "0" * 32}, 1).status_code == 409
    assert not alerts()
    response = move(client, state, 1, Authorization="sensitive", Cookie="redact=yes")
    assert response.status_code == 200
    assert "sensitive" not in str(alerts()) and "redact" not in str(alerts())
    assert len(alerts()) == 1


def test_bounded_round(api):
    client, alerts = api
    state = begin(client, "relay")
    for i in range(128):
        state = move(client, state, 1 - i % 2).json()
    assert not state["won"] and not state["legal"] and state["token"] is None
    assert "keyPart" not in state
    for _ in range(59):
        begin(client, "relay")
    assert (
        client.post(ROOT + "start", headers={"X-Arcade-Game": "relay"}).status_code
        == 429
    )
    assert len(alerts()) == 1
