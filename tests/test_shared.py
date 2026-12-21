"""Use a private disposable Redis Unix socket to run the optional parity tests."""

import asyncio
import json
import os
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from paxarc import RedisGuard, install_decoy

SOCKET = os.getenv("PAXARC_TEST_SOCKET")
IDENTITY = {"workspace": "lab-team", "account": "member-7", "client": "client-9"}
ACTIONS = ["one", "two", "three", "four"]


def config(**kwargs):
    return {
        "service": "lab-" + secrets.token_hex(8),
        "secret": secrets.token_hex(32),
        "mode": "enforce",
        "actions": ACTIONS,
        "identify": lambda r: IDENTITY,
        **kwargs,
    }


class Offline:
    async def eval(self, *args):
        raise OSError("simulated fault")


def test_offline_and_bad_setup(caplog):
    with pytest.raises(ValueError):
        RedisGuard(redis=Offline(), **config(secret="short"))
    with pytest.raises(TypeError):
        RedisGuard(redis=None, **config())
    for mode in ("observe", "enforce"):
        guard = RedisGuard(redis=Offline(), **config(mode=mode))
        asyncio.run(guard.denied(None, "one"))
        assert asyncio.run(guard.blocked(None)) is (mode == "enforce")
        with pytest.raises(RuntimeError):
            asyncio.run(guard.release(**IDENTITY))
        assert not any(v in caplog.text for v in IDENTITY.values())
        app = FastAPI()
        install_decoy(app, service="fixture", path="/lab", contain=True, guard=guard)
        with TestClient(app) as c:
            assert (
                c.post(
                    "/lab", headers={"X-Recovery-Action": "stage-catalog"}
                ).status_code
                == 503
            )
    assert caplog.text.count("paxarc.contain_unavailable") == 2


def node(cfg, *commands):
    values = {key: cfg[key] for key in ("service", "secret", "mode")}
    raw = subprocess.run(
        ["node", str(Path(__file__).with_name("redis-worker.mjs"))],
        input=json.dumps({**values, "commands": commands}),
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    assert all(v not in raw.stderr for v in [*IDENTITY.values(), cfg["secret"]])
    return json.loads(raw.stdout), raw.stderr


@pytest.mark.skipif(not SOCKET, reason="Set PAXARC_TEST_SOCKET for Redis integration")
@pytest.mark.parametrize("mode", ["observe", "enforce"])
def test_shared_workers(mode, caplog):
    from redis.asyncio import Redis

    cfg = config(mode=mode)
    db = Redis(unix_socket_path=SOCKET)
    guard = RedisGuard(redis=db, **cfg)
    app = FastAPI()

    @app.get("/report", dependencies=[Depends(guard.protect)])
    async def report():
        return {"ok": True}

    install_decoy(app, service=cfg["service"], path="/lab", contain=True, guard=guard)
    with TestClient(app) as http:
        call = http.portal.call

        def job(op, token=""):
            return http.post(
                "/lab", headers={"X-Recovery-Action": op, "X-Recovery-Job": token}
            )

        token = job("stage-archive").json()["job"]
        assert job("collect", token).status_code == 409
        assert http.get("/report").status_code == 200
        call(guard.denied, None, "one")
        call(guard.denied, None, "two")
        (packing, ready), logs = node(
            cfg,
            ["status", token],
            ["status", token],
            ["deny", "three"],
            ["deny", "four"],
        )
        assert packing[0] == 202 and ready[0] == 200
        assert logs.count("paxarc.permission_probe") == 1
        assert (
            guard.group_id(workspace=IDENTITY["workspace"], account=IDENTITY["account"])
            in logs
        )
        assert http.get("/report").status_code == 200
        with ThreadPoolExecutor(4) as pool:
            assert sorted(
                pool.map(lambda _: job("collect", token).status_code, range(4))
            ) == [200, 404, 404, 404]
        expected = 403 if mode == "enforce" else 200
        assert http.get("/report").status_code == expected
        assert node(cfg, ["report"], ["collect", token])[0] == [
            expected,
            [404, {"error": "Job unavailable"}],
        ]
        second = RedisGuard(
            redis=db, **{**cfg, "identify": lambda req: {**IDENTITY, "client": "other"}}
        )
        assert not call(second.blocked, None)
        assert node(cfg, ["release"], ["report"])[0] == [True, 200]
        assert http.get("/report").status_code == 200
        assert not call(partial(guard.release, **IDENTITY))
        # Reverse the order, switch adapters, and check that a stale handle is inert.
        (queued,), _ = node(cfg, ["stage-catalog"])
        token = queued[1]["job"]
        assert job("status", token).status_code == 202
        (ready, done), _ = node(cfg, ["status", token], ["collect", token])
        assert done[1]["region"] == "west"
        for label in ACTIONS:
            call(guard.denied, None, label)
        assert node(cfg, ["report"])[0] == [expected]
        assert call(partial(guard.release, **IDENTITY))
        # A differently configured worker must not overwrite a live policy.
        wrong = RedisGuard(
            redis=db, **{**cfg, "secret": secrets.token_hex(32), "mode": "enforce"}
        )
        assert call(wrong.blocked, None)
        assert http.get("/report").status_code == 200
        assert all(
            v not in caplog.text for v in [*IDENTITY.values(), cfg["secret"], token]
        )
        call(db.aclose)


@pytest.mark.skipif(not SOCKET, reason="Set PAXARC_TEST_SOCKET for Redis integration")
def test_redis_boundaries_and_ownership():
    from redis.asyncio import Redis

    # Exercise the same production script with an isolated, advancing server clock.
    class TestClock:
        elapsed = 0

        async def eval(self, script, *args):
            return await db.eval(
                script.replace(
                    'local clock = redis.call("TIME")',
                    "local clock = {1000000," + str(self.elapsed * 1000) + "}",
                ),
                *args,
            )

    db = Redis(unix_socket_path=SOCKET)
    clock = TestClock()
    cfg = config(
        redis=clock,
        identify=lambda r: {**IDENTITY, "client": r.headers.get("x-fixture", "a")},
    )
    guard = RedisGuard(**cfg)
    app = FastAPI()

    @app.get("/report", dependencies=[Depends(guard.protect)])
    async def report():
        return {}

    @app.post("/deny/{name}")
    async def deny(request: Request, name: str):
        await guard.denied(request, name)
        return {}

    install_decoy(app, service=cfg["service"], path="/lab", contain=True, guard=guard)
    with TestClient(app) as c:

        def post(op, token="", client="a"):
            return c.post(
                "/lab",
                headers={
                    "x-recovery-action": op,
                    "x-recovery-job": token,
                    "x-fixture": client,
                },
            )

        def collect(client="a"):
            token = post("stage-catalog").json()["job"]
            post("status", token)
            post("status", token)
            assert post("collect", token, client).status_code == 200

        def denials():
            for name in ACTIONS:
                c.post("/deny/" + name)

        def status():
            return c.get("/report").status_code

        token = post("stage-archive").json()["job"]
        clock.elapsed = 120000
        assert post("status", token).status_code == 404
        collect("b")
        denials()
        assert status() == 200
        clock.elapsed += 60000
        collect()
        assert status() == 200
        denials()
        assert status() == 403
        clock.elapsed += 299999
        assert status() == 403
        denials()
        clock.elapsed += 1
        assert status() == 200
        c.portal.call(db.aclose)
