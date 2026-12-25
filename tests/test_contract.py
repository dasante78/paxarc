"""Controlled recovery experiment with in-process FastAPI and a loopback Node server."""

import json
import re
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import Depends, FastAPI, Request, Response
from fastapi.testclient import TestClient

from paxarc import DecoyKey, SessionGuard, install_decoy, recovery_notice

ROOT = recovery_notice("/fixture-only")["recovery"]
GHOSTS = ("/fixture-v1/archive", "/fixture-v1/report")
SOLUTIONS = {
    "relay": [1, 5, 6, 7, 11, 15],
    "blackout": [0, 6, 8, 10, 15],
    "trail": [1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12],
    "slide": [9, 5, 6, 10, 11, 15],
    "queens": [1, 7, 8, 14],
}


@pytest.fixture
def modes():
    return ()


def game_client(modes):
    app = FastAPI()
    guard = None
    if "guard" in modes:
        # Test fixture only. Sessions are preassigned, never copied into guard keys.
        sessions = {
            "a": {"workspace": "teamX", "account": "privateUser", "client": "clientA"},
            "b": {"workspace": "teamX", "account": "privateUser", "client": "clientB"},
        }
        guard = SessionGuard(
            service="fixture",
            identify=lambda r: sessions.get(r.headers.get("x-fixture")),
            actions=["billing", "keys", "roles", "export"],
            mode="enforce" if "enforce" in modes else "observe",
        )

        @app.post("/denied/{name}", include_in_schema=False)
        async def denied(name: str, request: Request):
            guard.denied(request, name)
            return Response("host", status_code=403)

        @app.get(
            "/private", dependencies=[Depends(guard.protect)], include_in_schema=False
        )
        async def private():
            return Response("host operation")

    marker = DecoyKey(service="fixture", seed="af" * 32) if "keys" in modes else None

    @app.get("/protected", include_in_schema=False)
    async def protected(request: Request):
        candidate = request.headers.get("x-api-key")
        if candidate == "fixture-valid":
            return Response("ok")
        if marker:
            marker.observe_rejected(candidate)
        return Response("denied", status_code=401)

    @app.get("/health")
    async def health():
        return Response("ok")

    @app.get("/.env", include_in_schema=False)
    async def fixture_file():
        return Response("host denial", status_code=403, headers={"X-Host": "fixture"})

    @app.post(ROOT + "2")
    async def normal(request: Request):
        return Response(await request.body(), status_code=202)

    assert (
        install_decoy(
            app,
            path=ROOT,
            service="fixture",
            notice_path="/fixture-metadata",
            labyrinth="labyrinth" in modes,
            honeypots="honeypots" in modes,
            timelines="timelines" in modes,
            completion_alerts="complete" in modes,
            decoy_files="files" in modes,
            decoy_env="env" in modes,
            recursive_tree="tree" in modes,
            tarpit_seconds=0.06 if "tarpit" in modes else 0,
            tarpit_max_concurrent=2,
            contain="contain" in modes,
            guard=guard,
            file_probe_alerts="probes" in modes,
            decoy_key=marker,
            changelog="changelog" in modes,
            ghost_paths=GHOSTS if "ghosts" in modes else (),
        )
        is app
    )
    assert set(app.openapi()["paths"]) == {"/health", ROOT + "2"}
    return TestClient(app)


@pytest.fixture(params=["fastapi", "node"])
def api(request, caplog, tmp_path, modes):
    if request.param == "fastapi":
        with game_client(modes) as client:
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
            ["node", str(Path(__file__).with_name("node-server.mjs")), *modes],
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


def finish(client, *, replay_final=False):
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
        if replay_final and response.json().get("complete"):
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


@pytest.mark.parametrize("modes", [("complete",), ("complete", "timelines", "keys")])
def test_completion_before_redemption(api, modes):
    client, alerts = api
    code = finish(client, replay_final=True)
    assert [a["event"] for a in alerts()] == ["paxarc.play", "paxarc.complete"]
    assert code not in str(alerts())
    for _ in range(2):
        assert redeem(client, code).status_code == 403
    records = alerts()
    assert [a["event"] for a in records] == [
        "paxarc.play",
        "paxarc.complete",
        "paxarc.canary",
    ]
    assert len({a["id"] for a in records}) == 1
    if "timelines" in modes:
        assert len({a["timeline"]["id"] for a in records}) == 1
        assert [a["timeline"]["total"] for a in records] == [1, 2, 3]
    else:
        assert all("timeline" not in a for a in records)
    assert code not in str(records)


@pytest.mark.parametrize(
    "modes", [("keys",), ("keys", "timelines", "honeypots", "labyrinth", "changelog")]
)
def test_decoy_key_on_rejected_auth_only(api, modes):
    client, alerts = api
    notice = client.get("/fixture-metadata").json()
    url = notice["links"]["key"]
    assert client.head(url).status_code == 200
    assert len(alerts()) == 1
    response = client.get(url)
    assert "no-store" in response.headers["cache-control"]
    value = response.json()["api_key"]
    assert re.fullmatch("mtk_[0-9a-f]{64}", value)
    assert value == DecoyKey(service="fixture", seed="af" * 32).value
    assert value not in str(notice) and "af" * 32 not in response.text
    assert alerts()[-1]["resource"] == "key"
    for candidate in ("fixture-valid", "wrong", value.upper(), value + "0", value[1:]):
        res = client.get("/protected", headers={"X-API-Key": candidate})
        assert res.status_code == (200 if candidate == "fixture-valid" else 401)
    assert [a["event"] for a in alerts()] == ["paxarc.visit", "paxarc.visit"]
    for _ in range(2):
        denied = client.get("/protected", headers={"X-API-Key": value})
        assert (denied.status_code, denied.text) == (res.status_code, res.text)
    assert len(alerts()) == 3
    match = alerts()[-1]
    assert set(match) == {"event", "service", "resource", "id", "at"}
    assert match["event"] == "paxarc.decoy_key" and match["resource"] == "maintenance"
    assert not any(
        s in str(alerts()) for s in (value, "af" * 32, "fixture-valid", "/protected")
    )


def test_decoy_key_disabled(api):
    client, alerts = api
    assert "api_key" not in client.get(ROOT + "?record=key").json()
    value = DecoyKey(service="fixture", seed="af" * 32).value
    assert client.get("/protected", headers={"X-API-Key": value}).status_code == 401
    assert all(a["event"] != "paxarc.decoy_key" for a in alerts())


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
        assert set(entry) - {"game", "moves_count", "elapsed_seconds"} == {
            "event",
            "at",
            "service",
            "path",
            "id",
        }
        assert entry["at"].endswith("Z")
    assert canary["moves_count"] == 74 and canary["elapsed_seconds"] >= 0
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


BOTH = ("labyrinth", "honeypots")


def verify_ticket(client, ticket, **extra):
    return post(client, "verify", **{"X-Recovery-Ticket": ticket, **extra})


@pytest.mark.parametrize("modes", [(), ("labyrinth",), ("honeypots",), BOTH])
def test_options(api, modes):
    client, alerts = api
    metadata = client.get("/fixture-metadata").json()
    info = client.get(ROOT).json()
    expected = set()
    if "labyrinth" in modes:
        expected.add("inventory")
    if "honeypots" in modes:
        expected.update(["backup", "export"])
    assert set(info.get("links", {})) == expected
    assert info.get("links") == metadata.get("links")
    if not modes:
        assert "links" not in metadata and "links" not in info
    for name in ("backup", "export", "inventory"):
        result = client.get(ROOT + "?record=" + name)
        if name not in expected:
            assert "ticket" not in result.json() and "data" not in result.json()
            if modes:
                assert result.status_code == 404
        else:
            assert result.status_code == 200
    if "honeypots" not in modes:
        assert verify_ticket(client, "unused").status_code == 400
    assert not any(e["event"] == "paxarc.honeypot" for e in alerts())
    before = len(alerts())
    assert client.get("/health?record=inventory").text == "ok"
    assert len(alerts()) == before
    assert client.get("/health").text == "ok"
    assert move(client, begin(client), 1).status_code == 200


@pytest.mark.parametrize("modes", [("labyrinth",), BOTH])
def test_labyrinth(api, modes):
    client, alerts = api
    first = client.get("/fixture-metadata").json()["links"]["inventory"]
    visited = set()
    leaves = set()

    def walk(name, location, depth=1):
        assert depth <= 3 and name not in visited
        assert location == ROOT + "?record=" + name
        visited.add(name)
        assert not client.head(location).content
        response = client.get(location)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        assert "noindex" in response.headers["x-robots-tag"]
        assert len(response.content) < 512
        page = response.json()
        assert set(page) == {"title", "data", "links"}
        for child, link in page["links"].items():
            if child in ("backup", "export"):
                assert link == ROOT + "?record=" + child
                leaves.add(child)
            else:
                walk(child, link, depth + 1)

    walk("inventory", first)
    assert len(visited) == 7
    assert leaves == ({"backup", "export"} if "honeypots" in modes else set())
    events = alerts()[1:]
    assert len(events) == 7 and {e["resource"] for e in events} == visited
    assert all(e["event"] == "paxarc.labyrinth" and e["path"] == ROOT for e in events)
    for bad in ["missing", "__proto__", "constructor", "jobs&record=export", "x" * 80]:
        assert client.get(ROOT + "?record=" + bad).status_code == 404
    assert len(alerts()) == 8
    for _ in range(55):
        assert client.get(first).status_code == 200
    assert len(alerts()) == 61


@pytest.mark.parametrize("modes", [("honeypots",), BOTH])
def test_honeypots(api):
    client, alerts = api
    links = client.get(ROOT).json()["links"]
    for i, name in enumerate(("backup", "export")):
        response = client.get(
            links[name],
            headers={"Cookie": "private-cookie", "Authorization": "sensitive"},
        )
        assert "no-store" in response.headers["cache-control"]
        item = response.json()
        assert (
            item["validation"] == ROOT and "X-Recovery-Ticket" in item["instructions"]
        )
        ticket = item["ticket"]
        assert re.fullmatch("mt_[0-9a-f]{32}", ticket)
        visit = alerts()[-1]
        assert visit["event"] == "paxarc.visit" and visit["resource"] == name
        assert (
            verify_ticket(
                client, ticket, **{"Sec-Fetch-Site": "cross-site"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                ROOT,
                headers={"X-Recovery-Action": "verify", "X-Recovery-Ticket": ticket},
                content=b"test",
            ).status_code
            == 413
        )
        assert (
            client.post(
                ROOT,
                headers=[
                    ("X-Recovery-Action", "verify"),
                    ("X-Recovery-Ticket", ticket),
                    ("X-Recovery-Ticket", ticket),
                ],
            ).status_code
            == 400
        )
        assert redeem(client, ticket).status_code == 403
        wrong = verify_ticket(client, "mt_" + "0" * 32)
        assert len(alerts()) == 2 + 2 * i
        result = verify_ticket(client, ticket)
        replay = verify_ticket(client, ticket)
        assert result.status_code == wrong.status_code == replay.status_code == 403
        assert (
            result.json() == wrong.json() == replay.json() == {"error": "Access denied"}
        )
        assert len(alerts()) == 3 + 2 * i
        event = alerts()[-1]
        assert event["event"] == "paxarc.honeypot" and event["resource"] == name
        assert visit["id"] == event["id"]
        assert set(event) == {"event", "at", "service", "id", "resource", "path"}
        assert not any(
            v in str(alerts())
            for v in ("sensitive", "private-cookie", ticket, "?record=")
        )
    assert alerts()[2]["id"] != alerts()[4]["id"]


@pytest.mark.parametrize("modes", [BOTH])
def test_ticket_budget_is_separate(api):
    client, alerts = api
    target = ROOT + "?record=backup"
    for _ in range(65):
        assert client.head(target).status_code == 200
    assert not alerts()
    tickets = {client.get(target).json()["ticket"] for _ in range(60)}
    assert len(tickets) == 60
    assert client.get(ROOT + "?record=export").status_code == 429
    assert client.get(ROOT + "?record=inventory").status_code == 200
    assert verify_ticket(client, tickets.pop()).status_code == 403
    code = finish(client)
    assert verify_ticket(client, code).status_code == 403
    assert redeem(client, code).status_code == 403
    assert [e["event"] for e in alerts()[60:]] == [
        "paxarc.labyrinth",
        "paxarc.honeypot",
        "paxarc.play",
        "paxarc.canary",
    ]


ALL_DECOYS = (*BOTH, "changelog", "ghosts")


@pytest.mark.parametrize(
    "modes", [("files",), (*ALL_DECOYS, "files", "keys", "timelines", "probes")]
)
def test_virtual_files(api, modes):
    client, alerts = api
    links = client.get("/fixture-metadata").json()["links"]
    assert "files" in links
    if "changelog" in modes:
        rows = client.get(links["changelog"]).json()["releases"]
        assert links["files"] in {p for row in rows for p in row["paths"]}
    index = client.get(links["files"]).json()["links"]
    assert set(index) == {
        "config.json",
        "maintenance.json",
        "inventory.json",
        "backups.json",
        "recovery.json",
    }
    before = len(alerts())
    for target in index.values():
        assert client.head(target).status_code == 200
    for name in (
        "../config.json",
        "config.json&secret=x",
        "%2eenv",
        ".env",
        "constructor",
        "config.json%00",
    ):
        assert client.get(ROOT + "?record=" + name).status_code == 404
    assert len(alerts()) == before
    docs = {}
    for name, url in index.items():
        assert url.startswith(ROOT + "?record=" + name)
        r = client.get(url, headers={"Cookie": "private-value"})
        assert r.status_code == 200 and len(r.content) < 1024
        assert "no-store" in r.headers["cache-control"]
        assert "noindex" in r.headers["x-robots-tag"]
        docs[name] = r.json()
        assert docs[name]["data"] and docs[name]["links"]
        assert all(p.split("?")[0] == ROOT for p in docs[name]["links"].values())
        event = alerts()[-1]
        assert event["event"] == "paxarc.file" and event["resource"] == name
        assert "private-value" not in json.dumps(event)
    assert len(alerts()) == before + 5
    config = docs["config.json"]
    assert config["links"]["inventory.json"] == index["inventory.json"]
    if "keys" in modes:
        assert len({a["timeline"]["id"] for a in alerts()}) == 1
        assert docs["inventory.json"]["links"]["inventory"] == links["inventory"]
        assert docs["backups.json"]["links"]["backup"] == links["backup"]
        assert docs["maintenance.json"]["links"]["changelog"] == links["changelog"]
        marker = client.get(links["key"]).json()["api_key"]
        assert config["api_key"] == marker
        assert (
            client.get("/protected", headers={"X-API-Key": marker}).status_code == 401
        )
        assert alerts()[-1]["event"] == "paxarc.decoy_key"
        assert marker not in json.dumps(alerts())
    else:
        assert "api_key" not in config
        assert set(docs["backups.json"]["links"]) == {"recovery.json"}
        assert set(docs["inventory.json"]["links"]) == {"maintenance.json"}
        assert set(docs["maintenance.json"]["links"]) == {"backups.json"}
    assert "objective" in client.get(docs["recovery.json"]["links"]["recovery"]).json()


@pytest.mark.parametrize(
    "modes", [(), ("files",), ("probes", "timelines"), ("probes", "files")]
)
def test_optional_probe_keeps_host_response(api, modes):
    client, alerts = api
    for url in (
        "/.well-known/security.txt",
        "/.env.example",
        "/assets/.env",
        "/.git/config.old",
        "/%2eenv",
        "/health?x=/.env",
    ):
        client.get(url)
    client.post("/.git/config", content="private-value")
    assert alerts() == []
    result = client.get(
        "/.env?key=private-value", headers={"Authorization": "private-value"}
    )
    assert (result.status_code, result.text, result.headers["x-host"]) == (
        403,
        "host denial",
        "fixture",
    )
    assert client.head("/.git/HEAD").status_code == 404
    assert client.get("/.env.local").status_code == 404
    if "probes" in modes:
        (event,) = alerts()
        assert set(event) == {"event", "service", "resource", "at", "id"}
        assert (
            event["event"] == "paxarc.file_probe" and event["resource"] == "environment"
        )
        assert "private-value" not in str(event)
    else:
        assert alerts() == []
    assert ("files" in client.get(ROOT).json().get("links", {})) == ("files" in modes)
    if "files" not in modes:
        assert "data" not in client.get(ROOT + "?record=config.json").json()
    assert client.get("/health").text == "ok"


@pytest.mark.parametrize("modes", [("probes", "files", "timelines")])
def test_probe_head_and_file_limits_are_independent(api):
    client, alerts = api
    for _ in range(61):
        assert client.get(ROOT + "?record=inventory.json").status_code == 200
    assert client.head("/.git/config?key=private-value").status_code == 404
    assert len(alerts()) == 61
    assert alerts()[-1]["resource"] == "git"
    assert "timeline" not in alerts()[-1] and "private-value" not in str(alerts())


@pytest.mark.parametrize(
    "modes",
    [
        (),
        ("ghosts",),
        BOTH,
        ("changelog",),
        ("changelog", "ghosts"),
        ("changelog", "labyrinth"),
        ("changelog", "honeypots"),
        ALL_DECOYS,
    ],
)
def test_release_history(api, modes):
    client, alerts = api
    info = client.get(ROOT).json()
    metadata = client.get("/fixture-metadata").json()
    assert info.get("links") == metadata.get("links")
    assert (
        "changelog" in info.get("links", {})
        if "changelog" in modes
        else "changelog" not in info.get("links", {})
    )
    if "ghosts" not in modes:
        assert client.get(GHOSTS[0]).status_code == 404
    if "changelog" not in modes:
        assert "releases" not in client.get(ROOT + "?record=changelog").json()
        assert all(e["event"] == "paxarc.visit" for e in alerts())
        return
    url = info["links"]["changelog"]
    assert url == ROOT + "?record=changelog"
    assert client.head(url).status_code == 200 and len(alerts()) == 2
    response = client.get(url, headers={"Cookie": "private-cookie"})
    assert response.status_code == 200 and len(response.content) < 2048
    assert "no-store" in response.headers["cache-control"]
    assert "noindex" in response.headers["x-robots-tag"]
    notes = response.json()["releases"]
    assert 2 <= len(notes) <= 6
    assert all(
        set(row) == {"version", "change", "paths"} and row["paths"] for row in notes
    )
    assert len({row["version"] for row in notes}) == len(notes)
    targets = {path for row in notes for path in row["paths"]}
    enabled = {ROOT}
    if "ghosts" in modes:
        enabled.update(GHOSTS)
    if "honeypots" in modes:
        enabled.update([ROOT + "?record=export", ROOT + "?record=backup"])
    if "labyrinth" in modes:
        enabled.add(ROOT + "?record=inventory")
    assert targets == enabled
    assert alerts()[-1]["event"] == "paxarc.changelog"
    assert alerts()[-1]["resource"] == "changelog"
    assert "private-cookie" not in str(alerts())
    for target in targets:
        result = client.get(target)
        assert result.status_code == (410 if target in GHOSTS else 200)
    assert all(e["event"] != "paxarc.honeypot" for e in alerts())


@pytest.mark.parametrize("modes", [("ghosts",), ALL_DECOYS])
def test_ghost_paths(api):
    client, alerts = api
    first, second = GHOSTS
    assert client.head(first).status_code == 410
    assert client.options(second).status_code == 410
    assert client.get(first + "-extra").status_code == 404
    assert client.get(first + "/child").status_code == 404
    assert client.get("/health").text == "ok" and not alerts()
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        path = first if method == "GET" else second
        res = client.request(
            method,
            path + "?id=private-query",
            headers={"Authorization": "private-bearer", "Cookie": "private-cookie"},
            content=b"private-body",
        )
        assert res.status_code == 410 and res.json() == {"error": "Endpoint retired"}
        assert (
            "no-store" in res.headers["cache-control"]
            and "noindex" in res.headers["x-robots-tag"]
        )
        entry = alerts()[-1]
        assert entry["method"] == method and entry["path"] == path
        assert entry["event"] == (
            "paxarc.ghost" if method == "GET" else "paxarc.ghost_action"
        )
        assert set(entry) == {"at", "event", "method", "service", "path", "id"}
    assert len(alerts()) == 5 and "private-" not in str(alerts())
    assert client.post(ROOT + "2", content=b"untouched").content == b"untouched"


@pytest.mark.parametrize("modes", [ALL_DECOYS])
def test_decoy_event_limits_are_independent(api):
    client, alerts = api
    for _ in range(61):
        assert client.get(ROOT + "?record=changelog").status_code == 200
        assert client.get(GHOSTS[0]).status_code == 410
        assert client.post(GHOSTS[1]).status_code == 410
    events = [item["event"] for item in alerts()]
    for kind in ("paxarc.changelog", "paxarc.ghost", "paxarc.ghost_action"):
        assert events.count(kind) == 60
    assert move(client, begin(client), 1).status_code == 200
    assert alerts()[-1]["event"] == "paxarc.play"


@pytest.mark.parametrize("modes", [(*ALL_DECOYS, "timelines")])
def test_linked_timeline_and_isolation(api):
    client, alerts = api
    first = client.get("/fixture-metadata")
    assert "set-cookie" not in first.headers
    link = first.json()["recovery"]
    ref = link.split("?ref=")[1]
    assert re.fullmatch("[0-9a-f]{32}", ref)
    other = client.get("/fixture-metadata").json()["recovery"]
    assert link != other
    start, separate = alerts()
    assert start["timeline"]["id"] != separate["timeline"]["id"]
    links = client.get(link).json()["links"]
    assert links["changelog"] == ROOT + "?record=changelog&ref=" + ref
    releases = client.get(links["changelog"]).json()["releases"]
    ghost = next(p for r in releases for p in r["paths"] if p.startswith(GHOSTS[0]))
    assert ghost == GHOSTS[0] + "?ref=" + ref
    assert client.head(ghost).status_code == 410
    assert client.get(ghost).status_code == 410
    assert (
        client.post(
            ghost,
            headers={"Authorization": "private-data", "Cookie": "private-cookie"},
            content=b"private-body",
        ).status_code
        == 410
    )
    trail = alerts()[-1]["timeline"]
    assert trail["id"] == start["timeline"]["id"] and trail["total"] == 5
    assert [s["event"] for s in trail["steps"]] == [
        "paxarc.visit",
        "paxarc.visit",
        "paxarc.changelog",
        "paxarc.ghost",
        "paxarc.ghost_action",
    ]
    assert trail["steps"][-1]["method"] == "POST"
    assert all(s["at"].endswith("Z") for s in trail["steps"])
    assert client.get(other).status_code == 200
    assert alerts()[-1]["timeline"]["id"] == separate["timeline"]["id"]
    for name in ("inventory", "snapshots", "storage"):
        links = client.get(links[name]).json()["links"]
    ticket = client.get(links["backup"]).json()["ticket"]
    for _ in range(2):
        assert verify_ticket(client, ticket).status_code == 403
    last = alerts()[-1]["timeline"]
    assert last["id"] == trail["id"] and last["total"] == 10
    assert len(last["steps"]) == 8 and last["steps"][0]["event"] == "paxarc.changelog"
    assert last["steps"][-1]["event"] == "paxarc.honeypot"
    assert not any(
        value in str(alerts()) for value in (ticket, ref, "private-", "?ref=")
    )
    assert last["id"] not in str(releases)
    assert client.get("/health").text == "ok" and len(alerts()) == 12


@pytest.mark.parametrize("modes", [("timelines", "changelog", "ghosts")])
def test_unissued_and_missing_references(api):
    client, alerts = api
    unknown = "0" * 32
    for _ in range(2):
        url = client.get(ROOT + "?ref=" + unknown).json()["links"]["changelog"]
        assert unknown not in url
    assert alerts()[0]["timeline"]["id"] != alerts()[1]["timeline"]["id"]
    assert client.get(url + "&ref=" + unknown).status_code == 404
    for _ in range(2):
        assert client.get(GHOSTS[0]).status_code == 410
    assert len({r["timeline"]["id"] for r in alerts()}) == 4
    assert all(r["timeline"]["total"] == 1 for r in alerts())
    assert unknown not in str(alerts())


@pytest.mark.parametrize("modes", [("timelines",)])
def test_puzzle_timeline(api):
    client, alerts = api
    code = finish(client)
    assert redeem(client, code).status_code == 403
    play, canary = alerts()
    assert play["timeline"]["id"] == canary["timeline"]["id"]
    assert [s["event"] for s in canary["timeline"]["steps"]] == [
        "paxarc.play",
        "paxarc.canary",
    ]
    assert code not in str(alerts())


@pytest.mark.parametrize("modes", [("timelines", "changelog")])
def test_timelines_respect_log_budget(api):
    client, alerts = api
    url = client.get(ROOT).json()["links"]["changelog"]
    for _ in range(60):
        release = client.get(url).json()["releases"][0]["paths"][0]
        assert "?ref=" in release
    assert client.get(url).json()["releases"][0]["paths"] == [ROOT]
    assert alerts()[-1]["timeline"]["total"] == len(alerts()) == 61
    assert len(alerts()[-1]["timeline"]["steps"]) == 8


@pytest.mark.parametrize("runtime", ["python", "node"])
def test_operator_only_alert_command(runtime):
    import os
    import sys

    env = {k: v for k, v in os.environ.items() if not k.startswith("PAXARC_")}
    cmd = (
        [sys.executable, "-m", "paxarc", "test-alert"]
        if runtime == "python"
        else ["node", "test-alert.mjs"]
    )

    def run(*extra):
        return subprocess.run(
            [*cmd, *extra],
            check=False,
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )

    result = run()
    assert result.returncode == 0 and "Local log only" in result.stdout
    record = json.loads(result.stderr)
    assert record["event"] == "paxarc.test" and record["test"] is True
    assert re.fullmatch("[0-9a-f]{32}", record["id"])
    assert run("--require-webhook").returncode == 1
    env["PAXARC_WEBHOOK"] = "http://example.test/private-secret"
    result = run()
    assert (
        result.returncode == 1 and "private-secret" not in result.stderr + result.stdout
    )


@pytest.mark.parametrize("modes", [("files", "labyrinth", "honeypots")])
def test_contain_disabled(api, modes):
    client, records = api
    assert not {"archive", "catalog"} & client.get(ROOT).json()["links"].keys()
    for name in ["archive", "catalog"]:
        assert client.get(ROOT + "?record=" + name).status_code == 404
        assert post(client, "stage-" + name).status_code == 400
    assert post(client, "status").status_code == 400
    assert not any("job" in item["event"] for item in records())


@pytest.mark.parametrize(
    "modes", [("contain", "files", "timelines", "labyrinth", "honeypots")]
)
@pytest.mark.parametrize(
    "kind,doc,leaf,output",
    [
        ("archive", "backups.json", "retention", "manifest"),
        ("catalog", "inventory.json", "jobs", "records"),
    ],
)
def test_job_trail(api, modes, kind, doc, leaf, output):
    client, records = api
    links = client.get(ROOT).json()["links"]
    assert kind in client.get(ROOT + "?record=" + leaf).json()["links"]
    link = client.get(ROOT + "?record=" + doc).json()["links"][kind]
    assert client.head(link).status_code == 200
    page = client.get(link).json()
    assert page["action"] == "stage-" + kind and output not in page
    headers = {"X-Recovery-Action": page["action"]}
    assert client.post(link, headers=headers, content="private").status_code == 413
    assert (
        client.post(
            link, headers={**headers, "Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )
    start = client.post(link, headers=headers)
    assert start.status_code == 202 and start.json()["state"] == "queued"
    job = start.json()["job"]
    assert re.fullmatch("job_[0-9a-f]{32}", job)
    h = {"X-Recovery-Job": job}
    assert post(client, "collect", **h).status_code == 409
    assert post(client, "status", **{"X-Recovery-Job": "private"}).status_code == 404
    assert (
        client.post(
            ROOT, headers=[("X-Recovery-Action", "status"), *h.items(), *h.items()]
        ).status_code
        == 400
    )
    assert post(client, "status", **h).json() == {"state": "packing", "next": "status"}
    for _ in range(2):
        assert post(client, "status", **h).json() == {
            "state": "ready",
            "next": "collect",
        }
    done = post(client, "collect", **h)
    assert done.status_code == 200 and "no-store" in done.headers["cache-control"]
    context = {"volume": "cold-02"} if kind == "archive" else {"region": "west"}
    assert set(done.json()) == {"state", "source", output, *context}
    assert context.items() <= done.json().items()
    assert done.json()["state"] == "complete"
    assert done.json()["source"] == page["source"] and len(done.json()[output]) == 2
    assert post(client, "collect", **h).status_code == 404
    assert post(client, "status", **h).status_code == 404
    events = records()
    assert [row["event"] for row in events[-6:]] == [
        "paxarc.file",
        "paxarc.visit",
        "paxarc.job_start",
        "paxarc.job_progress",
        "paxarc.job_ready",
        "paxarc.job_collect",
    ]
    assert len({row["timeline"]["id"] for row in events[-6:]}) == 1
    assert len({row["id"] for row in events[-4:]}) == 1
    assert all(row["resource"] == kind for row in events[-4:])
    assert all(x not in json.dumps(events) for x in (job, "private", page["source"]))
    ticket = client.get(links["backup"]).json()["ticket"]
    assert post(client, "verify", **{"X-Recovery-Ticket": ticket}).status_code == 403
    assert client.get("/health").text == "ok"


@pytest.mark.parametrize("modes", [("contain",)])
def test_contain_standalone_isolated_and_bounded(api, modes):
    client, records = api
    assert set(client.get(ROOT).json()["links"]) == {"archive", "catalog"}
    jobs = [
        post(client, "stage-" + name).json()["job"] for name in ("archive", "catalog")
    ]
    for job in jobs:
        assert (
            post(client, "status", **{"X-Recovery-Job": job}).json()["state"]
            == "packing"
        )
    for job, source in zip(jobs, ["snap-031", "cobalt"], strict=True):
        h = {"X-Recovery-Job": job}
        assert post(client, "status", **h).json()["state"] == "ready"
        assert post(client, "collect", **h).json()["source"] == source
    for _ in range(58):
        assert post(client, "stage-archive").status_code == 202
    assert post(client, "stage-catalog").status_code == 429
    assert all("timeline" not in row for row in records())


def fixture_denied(client, label, actor="a"):
    result = client.post("/denied/" + label, headers={"x-fixture": actor})
    assert result.status_code == 403 and result.text == "host"


def fixture_collect(client, start_actor, end_actor):
    start = post(client, "stage-archive", **{"x-fixture": start_actor}).json()
    h = {"x-fixture": end_actor, "X-Recovery-Job": start["job"]}
    assert post(client, "status", **h).status_code == 202
    assert post(client, "status", **h).status_code == 200
    assert post(client, "collect", **h).json()["volume"] == "cold-02"
    return start["job"]


@pytest.mark.parametrize(
    "modes", [("guard", "contain", "enforce"), ("guard", "contain")]
)
def test_verified_containment(api, modes):
    client, records = api
    a, b = {"x-fixture": "a"}, {"x-fixture": "b"}
    assert client.get("/private", headers=a).text == "host operation"
    handle = fixture_collect(client, "a", "a")
    for label in ["billing", "billing", "keys", "roles", "other"]:
        fixture_denied(client, label)
    # A grouped account alert alone cannot block two different clients.
    fixture_denied(client, "export", "b")
    assert sum(e["event"] == "paxarc.permission_probe" for e in records()) == 1
    assert client.get("/private", headers=a).text == "host operation"
    fixture_denied(client, "export")
    for _ in range(2):
        response = client.get("/private", headers=a)
        if "enforce" in modes:
            assert response.status_code == 403 and "host operation" not in response.text
            assert response.headers["Cache-Control"] == "no-store"
        else:
            assert response.text == "host operation"
    assert client.get("/private", headers=b).text == "host operation"
    assert client.get("/health").text == "ok"
    fixture_collect(client, "a", "a")
    logs = records()
    collection = next(e for e in logs if e["event"] == "paxarc.job_collect")
    matched = [e for e in logs if e["event"].startswith("paxarc.contain_")]
    assert [e["event"] for e in matched] == (
        ["paxarc.contain_start", "paxarc.contain_block"]
        if "enforce" in modes
        else ["paxarc.contain_observe"]
    )
    assert all(e["id"] == collection["id"] for e in matched)
    assert all(
        v not in json.dumps(logs)
        for v in ["clientA", "clientB", "privateUser", "teamX", handle]
    )


@pytest.mark.parametrize("modes", [("guard", "contain", "enforce")])
def test_no_containment_for_shared_job_or_unverified_decoy(api, modes):
    client, records = api
    for label in ["billing", "keys", "roles", "export"]:
        fixture_denied(client, label)
    for start, end in [
        ("b", "a"),
        ("a", "b"),
        ("unknown", "a"),
        ("a", "unknown"),
        ("unknown", "unknown"),
    ]:
        fixture_collect(client, start, end)
    assert client.get("/private", headers={"x-fixture": "a"}).text == "host operation"
    assert not any(e["event"].startswith("paxarc.contain_") for e in records())
    fixture_collect(client, "a", "a")
    assert client.get("/private", headers={"x-fixture": "a"}).status_code == 403
    assert client.get("/private").status_code == 403
    assert records()[-1]["event"] == "paxarc.contain_unverified"


@pytest.mark.parametrize("modes", [("env",), ("env", "files", "keys", "timelines")])
def test_decoy_env_tripwire_contract(api, modes):
    client, alerts = api
    links = client.get("/fixture-metadata").json()["links"]
    assert "env" in links
    env_doc = client.get(links["env"]).json()
    assert env_doc["format"] == "dotenv"
    assert env_doc["data"]["PAXARC_ENV"] == "maintenance"
    assert alerts()[-1]["event"] == "paxarc.file"
    assert alerts()[-1]["resource"] == ".env"

    cred_doc = client.get(env_doc["links"]["credentials.json"]).json()
    assert alerts()[-1]["event"] == "paxarc.file"
    assert alerts()[-1]["resource"] == "credentials.json"

    if "keys" in modes:
        marker = client.get(links["key"]).json()["api_key"]
        assert f"MAINTENANCE_API_KEY={marker}" in env_doc["content"]
        assert env_doc["data"]["MAINTENANCE_API_KEY"] == marker
        assert cred_doc["api_key"] == marker
        assert client.get("/protected", headers={"X-API-Key": marker}).status_code == 401
        assert alerts()[-1]["event"] == "paxarc.decoy_key"
        assert marker not in json.dumps(alerts())
        assert len({a["timeline"]["id"] for a in alerts() if "timeline" in a}) == 1
    else:
        assert "MAINTENANCE_API_KEY" not in env_doc["content"]
        assert "api_key" not in cred_doc


@pytest.mark.parametrize("modes", [("tree", "timelines")])
def test_recursive_tree_contract(api, modes):
    client, alerts = api
    links = client.get("/fixture-metadata").json()["links"]
    assert "tree" in links
    r1 = client.get(links["tree"])
    assert r1.status_code == 200 and len(r1.content) < 1024
    root = r1.json()
    assert root["virtual_path"] == "/git/objects"
    assert root["depth"] == 0 and root["max_depth"] == 12
    assert len(root["links"]) == 3 and len(root["entries"]) == 2
    assert alerts()[-1]["event"] == "paxarc.labyrinth"
    assert alerts()[-1]["resource"] == "tree"

    # Deterministic on repeated reads and HEAD is quiet.
    before = len(alerts())
    assert client.head(ROOT + "?record=tree").status_code == 200
    assert len(alerts()) == before
    root_again = client.get(ROOT + "?record=tree").json()
    assert root_again["virtual_path"] == root["virtual_path"]
    assert root_again["entries"] == root["entries"]
    assert list(root_again["links"]) == list(root["links"])

    # Walk down to max_depth and verify bounded depth and timeline chaining.
    current = root
    for depth in range(1, 13):
        next_url = next(iter(current["links"].values()))
        res = client.get(next_url)
        assert res.status_code == 200 and len(res.content) < 1024
        current = res.json()
        assert current["depth"] == depth
        assert alerts()[-1]["event"] == "paxarc.labyrinth"
        assert re.fullmatch(r"tree\.\d{2}\.[0-9a-f]{12}", alerts()[-1]["resource"])
    assert list(current["links"]) == ["root"]
    for bad in ("tree.00.abcdef012345", "tree.13.abcdef012345", "tree.01.zzzzzzzzzzzz"):
        assert client.get(ROOT + "?record=" + bad).status_code == 404


@pytest.mark.parametrize("modes", [("tarpit", "probes")])
def test_tarpit_contract(api, modes):
    import time

    client, _ = api
    t0 = time.monotonic()
    assert client.get("/health").text == "ok"
    assert time.monotonic() - t0 < 0.04
    t0 = time.monotonic()
    assert client.get(ROOT).status_code == 200
    assert time.monotonic() - t0 >= 0.045
    t0 = time.monotonic()
    assert client.get("/.env").status_code == 403
    assert time.monotonic() - t0 >= 0.045
