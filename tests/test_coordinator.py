"""Exercise both ends of the coordinator protocol entirely in memory."""

import asyncio
import json
import secrets
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from flask import Flask

from paxarc import Defense, Event, Policy, install_flask, protect
from paxarc import coordinator as protocol
from paxarc.coordinator import Coordinator, RemoteDefense, scope_ids

TARGET = {"tenant": "tenant-private", "actor": "actor-private", "operation": "export"}
EVENT = Event(
    0,
    "actor-private",
    "/private",
    200,
    1,
    0,
    "normal",
    "allow",
    signals={"email": "never-copy"},
)


def send(app, path, body, headers, *, origin="https://coord.example"):
    async def post():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=origin
        ) as client:
            return await client.post(path, content=body, headers=headers)

    return asyncio.run(post())


@pytest.fixture
def network(monkeypatch, tmp_path):
    key = secrets.token_bytes(32)
    store = Defense(tmp_path / "coordinator", threshold=2)
    service = Coordinator(store, key=key)
    traces = []

    class PrivateConnection:
        def __init__(self, host, port, *, timeout, **kwargs):
            assert (
                timeout > 0
                and host == "coord.example"
                and kwargs["context"].check_hostname
            )

        def request(self, method, path, body, headers):
            assert method == "POST"
            traces.append((path, body, headers))
            self.response = send(service, path, body, headers)

        def getresponse(self):
            return SimpleNamespace(
                status=self.response.status_code,
                read=lambda n: self.response.content[:n],
                getheader=self.response.headers.get,
            )

        def close(self):
            pass

    monkeypatch.setattr(protocol, "HTTPSConnection", PrivateConnection)

    def client(**options):
        return RemoteDefense("https://coord.example", key=key, **options)

    return SimpleNamespace(
        key=key, service=service, client=client, traces=traces, store=store
    )


def test_end_to_end_authenticated_approval_and_minimization(network):
    one, two = network.client(), network.client()
    for idx, c in enumerate([one, two], 1):
        ticket = c.before(TARGET, enforce=True)
        assert ticket["reason"] == "normal"
        assert c.record(ticket, EVENT, window=60, enforce=True) == idx
    assert network.store.incidents()[0]["state"] == "pending"
    network.store.approve(1)
    assert one.before(TARGET, enforce=True)["reason"] == "adaptive_block"
    assert two.before(TARGET, enforce=True)["reason"] == "adaptive_block"
    assert (
        two.before({**TARGET, "actor": "another"}, enforce=True)["reason"] == "normal"
    )
    for text in (str(network.traces), json.dumps(network.store.events())):
        for value in [
            "tenant-private",
            "actor-private",
            "/private",
            "never-copy",
            network.key.hex(),
        ]:
            assert value not in text
    network.store.rollback(1)
    assert one.before(TARGET, enforce=True)["reason"] == "normal"
    network.store.set_limit(
        "export", 1, **scope_ids(network.key, TARGET["tenant"], TARGET["actor"])
    )
    assert two.before(TARGET, enforce=True)["reason"] == "operation_limit"


def test_ticket_reuse_and_duplicate_requests(network):
    client = network.client()
    ticket = client.before(TARGET, enforce=True)
    assert send(network.service, *network.traces[0]).status_code == 400
    client.record(ticket, EVENT, window=60, enforce=True)
    with pytest.raises(OSError):
        client.record(ticket, EVENT, window=60, enforce=True)
    assert network.store.status()["events"] == 1
    assert send(network.service, *network.traces[1]).status_code == 400


def test_reject_unsigned_malformed_stale_or_insecure_attempt(network, monkeypatch):
    client = network.client()
    client.before(TARGET, enforce=True)
    path, body, headers = network.traces[0]
    assert send(network.service, path, body, {}).status_code == 401
    assert send(network.service, path, body + b" ", headers).status_code == 401
    assert send(network.service, path, b"x" * 4097, headers).status_code == 413
    assert (
        send(
            network.service, path, body, headers, origin="http://coord.example"
        ).status_code
        == 404
    )
    assert send(network.service, "/admin/approve", body, headers).status_code == 404
    assert send(network.service, path + "?query", body, headers).status_code == 404
    monkeypatch.setattr(protocol, "time", lambda: int(headers["X-Paxarc-Time"]) + 31)
    assert send(network.service, path, body, headers).status_code == 401


def test_clock_expiry_for_delayed_outcome(network, monkeypatch):
    client = network.client()
    ticket = client.before(TARGET, enforce=True)
    now = int(protocol.time())
    monkeypatch.setattr(protocol, "time", lambda: now + 301)
    with pytest.raises(OSError):
        client.record(ticket, EVENT, window=60, enforce=True)
    assert not network.store.events()


def test_signed_response_required(network, monkeypatch):
    fake = json.dumps(
        {"token": secrets.token_hex(16), "reason": "normal", "retry": 0}
    ).encode()
    monkeypatch.setattr(
        protocol.HTTPSConnection,
        "getresponse",
        lambda self: SimpleNamespace(
            status=200, read=lambda n: fake, getheader=lambda *args: ""
        ),
    )
    with pytest.raises(OSError):
        network.client().before(TARGET, enforce=True)


@pytest.mark.parametrize(
    "mode,on_unavailable,denied,expected",
    [
        ("monitor", "deny", False, 200),
        ("alert", "deny", False, 200),
        ("protect", "deny", False, 503),
        ("protect", "local", False, 200),
        ("protect", "deny", True, 403),
        ("protect", "local", True, 403),
    ],
)
def test_outage_policy(network, mode, on_unavailable, denied, expected, caplog):
    bad = RemoteDefense(
        "https://coord.example",
        key=secrets.token_bytes(32),
        on_unavailable=on_unavailable,
    )
    flask = Flask(__name__)
    flask.add_url_rule("/export", "export", lambda: "ok")
    g = install_flask(
        flask,
        Policy(mode=mode),
        defense=bad,
        scope=lambda _: TARGET,
        denied=lambda _: denied,
    )
    response = flask.test_client().get("/export")
    assert response.status_code == expected
    if expected == 503:
        assert response.headers["Retry-After"] == "1"
        assert g.events[-1].reason == "coordinator_unavailable"
    assert not network.store.events()
    assert "tenant-private" not in caplog.text


def test_asgi_offloads_network_and_preserves_enforcement(network):
    app = FastAPI()
    threads = set()

    @app.get("/example")
    async def example():
        assert threading.get_ident() not in threads
        return {}

    def identify(_):
        threads.add(threading.get_ident())
        return TARGET

    protect(app, Policy(mode="protect"), defense=network.client(), scope=identify)
    with TestClient(app) as client:
        assert client.get("/example").status_code == 200
        assert client.get("/example").status_code == 200
        network.store.approve(1)
        assert client.get("/example").status_code == 429
    assert network.store.events()[0]["status"] == 429


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "http://localhost",
        "http://127.0.0.1.example.org",
        "http://127.0.0.1:0",
        "http://127.0.0.1:",
        "http://[::1]extra",
        "https://user:pass@example.org",
        "https://example.org?key=test",
        "https://example.org#hidden",
        "https://example.org/route",
        "http://127.0.0.1\t",
    ],
)
def test_endpoint_validation(url):
    with pytest.raises(ValueError):
        RemoteDefense(url, key=secrets.token_bytes(32))


def test_client_and_service_config_validation(tmp_path):
    d = Defense(tmp_path / "db")
    for secret in ("not-bytes", b"short", b"", secrets.token_bytes(129)):
        with pytest.raises(ValueError):
            Coordinator(d, key=secret)
        with pytest.raises(ValueError):
            RemoteDefense("https://example.org", key=secret)
    for timeout in (0, True, -1, float("inf"), 6):
        with pytest.raises(ValueError):
            RemoteDefense(
                "https://example.org", key=secrets.token_bytes(32), timeout=timeout
            )
    for url in ("http://127.0.0.1:8500", "http://[::1]:8500"):
        RemoteDefense(url, key=secrets.token_bytes(32))
