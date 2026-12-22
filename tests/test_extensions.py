"""Versioned event contract and in-process extension isolation."""

import asyncio
import json
import subprocess
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from paxarc import (
    DecoyKey,
    Extensions,
    PermissionMonitor,
    RedisGuard,
    SessionGuard,
    VolumeMonitor,
    install_decoy,
)

ROOT = Path(__file__).resolve().parents[1]


def scenario():
    events = []
    service = "orders"
    path = "/private-fixture"
    page = {"title": "Audit ledger", "data": {"batch": "example-only"}}
    ext = Extensions(service=service)
    ext.decoy("ledger", page)
    ext.detector("ledger-read", lambda e: e["evidence"].get("resource") == "x-ledger")
    ext.detector("held", lambda e: "on-hold" in e["evidence"].get("signals", []))
    ext.policy(
        "hold-exports",
        lambda e: e["evidence"]["operation"] == "export" and "held" in e["matches"],
    )
    ext.destination("capture", events.append)
    page["data"]["batch"] = "changed"
    config = {"service": service, "extensions": ext}
    identity = {
        "workspace": "private-workspace",
        "account": "private-user",
        "client": "private-session",
    }
    guard = SessionGuard(
        **config, identify=lambda _: identity, actions=["write", "read"], threshold=2
    )
    key = DecoyKey(**config)
    app = FastAPI()
    install_decoy(
        app,
        **config,
        path=path,
        timelines=True,
        guard=guard,
        contain=True,
        file_probe_alerts=True,
    )
    with TestClient(app, headers={"authorization": "private-candidate"}) as client:
        link = client.get(path + "?ignored=private-query").json()["links"]["x-ledger"]
        assert client.head(link).status_code == 200
        assert client.get(path + "?record=x-other").status_code == 404
        assert client.get(link).json()["data"]["batch"] == "example-only"
        assert client.get("/.env").status_code == 404
        key.observe_rejected(key.value)
        for action in ["write", "read"]:
            guard.denied(None, action)
        job = client.post(path, headers={"x-recovery-action": "stage-archive"}).json()[
            "job"
        ]
        for action in ["status", "status", "collect"]:
            client.post(
                path, headers={"x-recovery-action": action, "x-recovery-job": job}
            )
    VolumeMonitor(**config, count_limit=1).completed(
        workspace=identity["workspace"], account=identity["account"], bytes_sent=123
    )
    assert not ext.blocked("export", ["on-hold"])
    assert not ext.blocked("export")
    ext.test()["evidence"]["fake"] = "private-mutation"
    assert ext.flush()
    return events


def test_event_parity_and_privacy(caplog):
    schema = json.loads((ROOT / "paxarc/ui/event-v1.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    python = scenario()
    node = json.loads(
        subprocess.check_output(["node", str(ROOT / "tests/extension-scenario.mjs")])
    )
    legacy = [json.loads(r.message) for r in caplog.records if r.name == "paxarc"]
    assert all("version" not in r and "matches" not in r for r in legacy)
    assert [r["id"] for r in legacy] == [
        e["correlation"]["activity_id"] for e in python[:-3]
    ]
    for events in (python, node):
        assert len({e["id"] for e in events}) == len(events)
        assert [e["type"].removeprefix("paxarc.") for e in events] == [
            "visit",
            "custom_decoy",
            "file_probe",
            "decoy_key",
            "permission_probe",
            "job_start",
            "job_progress",
            "job_ready",
            "job_collect",
            "contain_observe",
            "bulk_access",
            "operation",
            "operation",
            "test",
        ]
        assert (
            events[0]["correlation"]["timeline_id"]
            == events[1]["correlation"]["timeline_id"]
        )
        assert events[1]["matches"] == ["ledger-read"]
        assert len({e["correlation"]["activity_id"] for e in events[5:10]}) == 1
        assert events[-3]["decision"] == "would_block"
        assert events[-3]["vetoes"] == ["hold-exports"]
        assert events[-2]["decision"] == "no_veto"
        for marker in ("private-", "mtk_", "example-only", "job_", "ref="):
            assert marker not in json.dumps([e["evidence"] for e in events])
        for event in events:
            validator.validate(event)
            assert not event["errors"]
            # Compare every non-random field and the presence of each correlation ID.
            del event["at"], event["id"]
            event["correlation"] = sorted(event["correlation"])
    assert python == node


@pytest.mark.parametrize("mode", ["observe", "enforce"])
def test_veto_only_and_callback_isolation(mode):
    events = []
    ext = Extensions(service="orders", mode=mode)

    def broken(event):
        event["evidence"].clear()
        raise RuntimeError("private-failure")

    ext.detector("fault", broken).detector(
        "export", lambda e: e["evidence"]["operation"] == "export"
    )
    ext.policy("bad", lambda _: 1).policy("never", lambda _: False)
    ext.destination("offline", broken).destination("capture", events.append)
    assert ext.blocked("export") is (mode == "enforce")
    assert ext.flush()
    assert events[0]["errors"] == ["detector.fault", "policy.bad"]
    assert events[0]["matches"] == ["export"]
    assert not events[0]["vetoes"]
    assert "private-failure" not in json.dumps(events)
    assert ext.stats()["destinations"]["offline"]["errors"] == 1
    assert ext.stats()["failures"]["policy.bad"] == 1
    rules = Extensions(service="orders", mode=mode)
    rules.policy("stop", lambda e: e["evidence"]["operation"] == "export").policy(
        "other", lambda _: False
    )
    assert rules.blocked("export") is (mode == "enforce")
    assert not rules.blocked("read")
    assert (
        not Extensions(service="orders", mode=mode)
        .detector("fault", broken)
        .blocked("export")
    )


def test_independent_bounded_delivery():
    gate = threading.Event()
    events = []
    ext = Extensions(service="orders")
    ext.destination("slow", lambda _: gate.wait(5)).destination("fast", events.append)
    try:
        for _ in range(33):
            ext.test()
        assert not ext.flush(0)
        assert ext.stats()["destinations"]["slow"] == {
            "pending": 32,
            "dropped": 1,
            "errors": 0,
        }
    finally:
        gate.set()
    assert ext.flush() and events
    event_id = ext.test()["id"]
    assert ext.flush()
    assert events[-1]["id"] == event_id


def test_shared_guard_outage_still_vetoes():
    class Offline:
        async def eval(self, *args):
            raise OSError("private-detail")

    events = []
    ext = Extensions(service="orders")
    ext.destination("offline", lambda _: 1 / 0).destination("capture", events.append)
    guard = RedisGuard(
        service="orders",
        redis=Offline(),
        extensions=ext,
        secret="ab" * 32,
        mode="enforce",
        actions=["read", "write"],
        threshold=2,
        identify=lambda _: {
            "workspace": "private-team",
            "account": "private-user",
            "client": "private-session",
        },
    )
    assert asyncio.run(guard.blocked(None))
    assert ext.flush()
    assert events[0]["type"] == "paxarc.contain_unavailable"
    assert "private-" not in json.dumps(events)
    assert ext.stats()["destinations"]["offline"]["errors"] == 1


def test_registration_scope_and_bounds():
    with pytest.raises(ValueError):
        Extensions(service="a", mode="allow")
    ext = Extensions(service="orders")
    for name in ["../file", "a" * 21, "", "bad.name"]:
        with pytest.raises(ValueError):
            ext.detector(name, bool)
    for data in [
        {},
        {"value": "https://invalid"},
        {"value": ["nested"]},
        {"value": "x" * 161},
    ]:
        with pytest.raises(ValueError):
            ext.decoy("page", {"title": "Page", "data": data})
    with pytest.raises(ValueError):
        PermissionMonitor(
            service="wrong", actions=["x", "y"], threshold=2, extensions=ext
        )
    for n in range(16):
        ext.detector(f"rule-{n}", lambda _: False)
    with pytest.raises(ValueError):
        ext.detector("extra", bool)
    ext.policy("rule-0", lambda _: False)
    with pytest.raises(ValueError):
        ext.policy("rule-0", bool)
    for args in [("bad label", []), ("export", ["a", "a"]), ("export", ["a/b"])]:
        with pytest.raises(ValueError):
            ext.blocked(*args)
    ext.test()
    with pytest.raises(RuntimeError):
        ext.destination("late", print)
