import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_contract import ROOT, begin, finish, move, post, redeem

from paxarc import DecoyKey, install_decoy, recovery_notice
from paxarc.alerts import Alerts


def install(**kwargs):
    return install_decoy(FastAPI(), path=ROOT, service="fixture", **kwargs)


def test_file_probe_limits_and_host_failure_isolation(monkeypatch, caplog):
    for kwargs in ({"decoy_files": "false"}, {"file_probe_alerts": 1}):
        with pytest.raises(TypeError):
            install(**kwargs)
    clock = MagicMock()
    monkeypatch.setattr("paxarc.probes.time", clock)
    clock.monotonic.return_value = 0
    queued = MagicMock()
    monkeypatch.setattr(Alerts, "_enqueue", queued)
    with TestClient(
        install(
            file_probe_alerts=True,
            timelines=True,
            webhook="https://example.test/receiver",
        )
    ) as client:
        for tick in (0, 1, 59, 60):
            clock.monotonic.return_value = tick
            assert (
                client.get("/.env.production?secret=private-value").status_code == 404
            )
        assert caplog.text.count("paxarc.file_probe") == 2
        clock.monotonic.return_value = 120
        monkeypatch.setattr(Alerts, "_log", MagicMock(side_effect=OSError))
        assert client.get("/.git/HEAD").status_code == 404
    payloads = [json.loads(call.args[1]) for call in queued.call_args_list]
    assert len(payloads) == 2 and "private-value" not in str(payloads)
    assert all("path" not in p and "timeline" not in p for p in payloads)


def test_decoy_key_rotation_placement_and_limits(monkeypatch, caplog):
    seed = "aa" * 32
    marker = DecoyKey(service="fixture", placement="vault", seed=seed)
    assert (
        marker.value != DecoyKey(service="second", placement="vault", seed=seed).value
    )
    assert marker.value != DecoyKey(service="fixture", seed=seed).value
    assert DecoyKey(service="fixture").value != DecoyKey(service="fixture").value
    for kwargs in ({"seed": "wrong"}, {"placement": "a/b"}, {"service": ""}):
        with pytest.raises(ValueError):
            DecoyKey(**{"service": "fixture", **kwargs})
    for kwargs in ({"completion_alerts": 1}, {"decoy_key": "private-value"}):
        with pytest.raises(TypeError):
            install(**kwargs)
    clock = MagicMock()
    monkeypatch.setattr("paxarc.keys.time", clock)
    clock.monotonic.return_value = 0
    for other in (None, b"", "é" * len(marker.value), "wrong"):
        assert marker.observe_rejected(other) is None
    assert not caplog.records
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert (
            list(pool.map(marker.observe_rejected, [marker.value] * 10)) == [None] * 10
        )
    clock.monotonic.return_value = 60
    marker.observe_rejected(marker.value)
    assert caplog.text.count("paxarc.decoy_key") == 2
    assert seed not in caplog.text and marker.value not in caplog.text
    clock.monotonic.return_value = 120
    monkeypatch.setattr(Alerts, "_log", MagicMock(side_effect=OSError))
    assert marker.observe_rejected(marker.value) is None


def test_key_and_completion_webhook_payloads(monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(Alerts, "_deliver", lambda _, body: sent.append(body) or 204)
    target = "https://example.test/receiver"
    marker = DecoyKey(service="fixture", webhook=target)
    marker.observe_rejected(marker.value)
    with TestClient(install(webhook=target, completion_alerts=True)) as client:
        code = finish(client)
        assert redeem(client, code).status_code == 403
    # Wait for the independent best-effort delivery threads.
    import time

    deadline = time.monotonic() + 2
    while len(sent) < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sorted(json.loads(body)["event"] for body in sent) == [
        "paxarc.canary",
        "paxarc.complete",
        "paxarc.decoy_key",
        "paxarc.play",
    ]
    assert sorted(sent) == sorted(
        r.getMessage() for r in caplog.records if r.name == "paxarc"
    )
    assert marker.value not in str(sent) and code not in str(sent)


def test_namespaces():
    app = install()
    assert ROOT not in str(app.openapi())
    assert recovery_notice(ROOT)["recovery"] == ROOT
    for path in (ROOT, "/", "/../x", "abc", "/x?y", "//example", "/a/"):
        with pytest.raises(ValueError):
            install_decoy(app, path=path, service="fixture")
    for path in (ROOT, "/health/", "/openapi.json"):
        with pytest.raises(ValueError):
            install(notice_path=path)
    assert TestClient(app).get("/fixture-metadata").status_code == 404
    for url in ("http://example.test", "https://a:b@example.test", "https:///"):
        with pytest.raises(ValueError):
            install(webhook=url)
    with pytest.raises(ValueError):
        install_decoy(FastAPI(), path=ROOT, service="line\nbreak")
    app = FastAPI()
    app.get("/{path:path}")(lambda: "fallback")
    with pytest.raises(ValueError):
        install_decoy(app, path=ROOT, service="fixture")


def test_expiration_and_capacity(monkeypatch):
    now = MagicMock()
    monkeypatch.setattr("paxarc.decoy.time", now)
    with TestClient(install()) as client:
        for n in range(257):
            now.monotonic.return_value = n
            r = post(client, "start")
            assert r.status_code == (200 if n < 256 else 429)
            if n == 0:
                state = r.json()
        now.monotonic.return_value = 600
        assert move(client, state, 1).status_code == 409
        assert post(client, "start").status_code == 200


def test_expired_code_is_quiet(monkeypatch, caplog):
    now = MagicMock()
    monkeypatch.setattr("paxarc.decoy.time", now)
    now.monotonic.return_value = 0
    with TestClient(install()) as client:
        code = finish(client)
        now.monotonic.return_value = 600
        assert redeem(client, code).status_code == 403
    assert "paxarc.canary" not in caplog.text


def test_racing_moves(caplog):
    with TestClient(install()) as client:
        state = begin(client)
        with ThreadPoolExecutor(max_workers=4) as pool:
            codes = list(
                pool.map(lambda _: move(client, state, 1).status_code, range(4))
            )
    assert sorted(codes) == [200, 409, 409, 409]
    assert caplog.text.count("paxarc.play") == 1


def test_webhook(monkeypatch, caplog):
    conn = MagicMock()
    monkeypatch.setattr("http.client.HTTPSConnection", conn)
    sink = Alerts("test", ROOT, "https://example.test/private")
    conn.return_value.getresponse.return_value.__enter__.return_value.status = 302
    sink.signal("paxarc.play", "fixture", "relay")
    assert sink.slots.acquire(timeout=2) and sink.slots.acquire(timeout=2)
    sink.signal("paxarc.play", "fixture", "relay")
    sink.visit()
    conn.assert_called_once_with("example.test", None, timeout=3)
    method, path, body, _ = conn.return_value.request.call_args.args
    assert (
        method == "POST" and path == "/private" and json.loads(body)["game"] == "relay"
    )
    sink.signal("paxarc.canary", "fixture")
    assert sink.priority.acquire(timeout=2)
    assert conn.call_count == 2
    assert "rejected" in caplog.text and "busy" in caplog.text
    assert "private" not in caplog.text


def test_ticket_expiration_and_race(monkeypatch, caplog):
    now = MagicMock()
    monkeypatch.setattr("paxarc.decoy.time", now)
    now.monotonic.return_value = 0
    url = ROOT + "?record=backup"
    for value in ("false", None, 1):
        with pytest.raises(TypeError):
            install(labyrinth=value)
    with TestClient(install(honeypots=True)) as client:
        ticket = client.get(url).json()["ticket"]
        now.monotonic.return_value = 120
        headers = {"X-Recovery-Action": "verify", "X-Recovery-Ticket": ticket}
        assert client.post(ROOT, headers=headers).status_code == 403
        assert "paxarc.honeypot" not in caplog.text
        headers["X-Recovery-Ticket"] = client.get(url).json()["ticket"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            codes = list(
                pool.map(
                    lambda _: client.post(ROOT, headers=headers).status_code, range(4)
                )
            )
        assert codes == [403] * 4
        assert caplog.text.count("paxarc.honeypot") == 1


def test_legacy_option_preserves_alert_rules(caplog):
    with pytest.raises(ValueError, match="only one"):
        install(honeypots=False, honeytokens=True)
    with pytest.raises(TypeError):
        install(honeytokens="false")
    with TestClient(install(honeytokens=True)) as client:
        ticket = client.get(ROOT + "?record=backup").json()["ticket"]
        headers = {"X-Recovery-Action": "verify", "X-Recovery-Ticket": ticket}
        for _ in range(2):
            assert client.post(ROOT, headers=headers).status_code == 403
    assert caplog.text.count("paxarc.honeytoken") == 1
    assert "paxarc.honeypot" not in caplog.text and ticket not in caplog.text


def test_ghost_paths_are_checked_before_registration():
    app = FastAPI()
    app.post("/live/{item}")(lambda item: item)
    previous = list(app.routes)
    for paths in (
        "/text",
        [ROOT],
        ["/notice"],
        ["/ok", "/ok"],
        ["/valid", "/live/report"],
        ["/wild/*"],
        ["/a/"],
        ["//host"],
        ["/a?x"],
        [f"/g{i}" for i in range(9)],
    ):
        with pytest.raises(ValueError):
            install_decoy(
                app,
                path=ROOT,
                service="fixture",
                notice_path="/notice",
                ghost_paths=paths,
            )
        assert app.routes == previous
    with pytest.raises(TypeError):
        install(changelog="false")
    install_decoy(
        app, path=ROOT, service="fixture", ghost_paths=[f"/g{i}" for i in range(8)]
    )
    assert set(app.openapi()["paths"]) == {"/live/{item}"}
    with TestClient(app) as client:
        assert client.post("/live/report").json() == "report"
        assert client.get("/g7").status_code == 410


def test_timeline_expiry_and_capacity(monkeypatch):
    from paxarc.timeline import Timelines

    with pytest.raises(TypeError):
        install(timelines="false")
    now = MagicMock()
    monkeypatch.setattr("paxarc.timeline.time", now)
    now.monotonic.return_value = 0
    track = Timelines()
    ref = track.append({}, None)
    for _ in range(255):
        track.append({}, None)
    assert track.append({}, ref) == ref
    track.append({}, None)
    assert track.append({}, ref) != ref
    assert len(track.trails) == 256
    recent = track.append({}, None)
    now.monotonic.return_value = 600
    assert track.append({}, recent) != recent
    assert len(track.trails) == 1


@pytest.mark.parametrize("status", [200, 204, 302, 503])
def test_alert_test_checks_delivery(status, monkeypatch, caplog, capsys):
    from paxarc.__main__ import main

    conn = MagicMock()
    monkeypatch.setattr("http.client.HTTPSConnection", conn)
    monkeypatch.setattr("sys.argv", ["paxarc", "test-alert", "--require-webhook"])
    monkeypatch.setenv("PAXARC_WEBHOOK", "https://example.test/private-url")
    monkeypatch.setenv("PAXARC_SERVICE", "fixture")
    monkeypatch.setenv("PAXARC_PATH", ROOT)
    conn.return_value.getresponse.return_value.__enter__.return_value.status = status
    assert main() == (0 if status < 300 else 1)
    method, path, body, _ = conn.return_value.request.call_args.args
    assert method == "POST" and path == "/private-url"
    assert json.loads(body) == json.loads(caplog.records[-1].getMessage())
    assert json.loads(body)["test"] is True and json.loads(body)["service"] == "fixture"
    assert "private-url" not in (caplog.text + str(capsys.readouterr()))
    conn.assert_called_once()


def test_job_expiry(monkeypatch):
    with pytest.raises(TypeError):
        install(contain="false")
    clock = MagicMock()
    monkeypatch.setattr("paxarc.decoy.time", clock)
    clock.monotonic.return_value = 0
    with TestClient(install(contain=True)) as client:
        h = {"X-Recovery-Job": post(client, "stage-archive").json()["job"]}
        clock.monotonic.return_value = 119
        assert post(client, "status", **h).status_code == 202
        clock.monotonic.return_value = 120
        assert post(client, "status", **h).status_code == 404
