"""Loopback console workflow with an ephemeral operator session."""

import json
import threading
from urllib.parse import urlsplit

import httpx
import pytest

from paxarc import Defense, Event
from paxarc.console import server
from paxarc.settings import Settings
from paxarc.supervisor import Supervisor


@pytest.fixture
def connected(tmp_path):
    store = Defense(tmp_path / "state.sqlite", threshold=2)
    for i in range(2):
        ticket = store.before(
            {"tenant": "private-org", "actor": "private-user", "operation": "export"},
            enforce=True,
        )
        store.record(
            ticket,
            Event(
                0, "private-user", "/private-path", 200, i + 1, 0, "live_flag", "flag"
            ),
            window=60,
            enforce=True,
        )
    Supervisor(store, Settings()).poll()
    http, url = server(store, Settings(), 0)
    token = urlsplit(url).fragment
    origin = url.split("/#")[0]
    thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    try:
        with httpx.Client(base_url=origin, trust_env=False) as client:
            yield client, {"Authorization": "Bearer " + token, "Origin": origin}, store
    finally:
        http.shutdown()
        http.server_close()
        thread.join(2)


def test_console_session(connected):
    client, headers, store = connected
    for url in ["/", "/console.js", "/console.css"]:
        response = client.get(url)
        assert (
            response.status_code == 200
            and "no-store" in response.headers["Cache-Control"]
        )
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert headers["Authorization"].split()[1] not in response.text
    assert client.get("/state").status_code == 403
    assert (
        client.get("/state", headers={**headers, "Host": "other.invalid"}).status_code
        == 403
    )
    action = {"op": "approve", "id": 1, "version": 0}
    assert (
        client.post(
            "/control", json=action, headers={"Origin": headers["Origin"]}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/control",
            json=action,
            headers={**headers, "Origin": "https://other.invalid"},
        ).status_code
        == 403
    )
    response = client.get("/state", headers=headers)
    assert response.status_code == 200
    assert all(
        value not in response.text
        for value in (
            "private-user",
            "private-org",
            "private-path",
            store.incidents()[0]["scope"],
        )
    )
    result = response.json()
    assert (
        result["status"]["pending"] == 1
        and result["analyses"][0]["recommendation"] == "limit"
    )


def test_console_control(connected):
    client, headers, store = connected

    def control(op, **fields):
        return client.post(
            "/control", json={"id": 1, "op": op, **fields}, headers=headers
        )

    assert control("preview", cap=1).json()["successful"] == 1
    assert control("approve", cap=1, version=None).status_code == 409
    assert control("approve", cap=1, version=0).json()["ok"]
    assert control("rollback", version=0).status_code == 409
    assert control("rollback", version=1).json()["ok"]
    assert control("set", version=2, operation="export", cap=10).json()["ok"]
    assert control("undo", version=3, id=store.history()[0]["id"]).json()["ok"]
    assert not store.rules()
    assert json.dumps(store.status())
