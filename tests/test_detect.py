import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest

from paxarc import PermissionMonitor
from paxarc.alerts import Alerts

ACTIONS = ["keys.create", "billing.edit", "data.export", "roles.edit"]
IDENTITY = {"workspace": "tenant-private", "account": "user-private"}


@pytest.fixture
def clock(monkeypatch):
    clock = MagicMock()
    clock.monotonic.return_value = 0
    monkeypatch.setattr("paxarc.detect.time", clock)
    return clock.monotonic


def test_grouped_denials_are_isolated_and_redacted(caplog):
    monitor = PermissionMonitor(service="test", actions=ACTIONS)
    for action in ACTIONS[:-1] * 8 + ["unknown", None, "secret/url", []]:
        assert monitor.denied(**IDENTITY, action=action) is None
    monitor.denied(workspace="other", account=IDENTITY["account"], action=ACTIONS[-1])
    monitor.denied(account="other", workspace=IDENTITY["workspace"], action=ACTIONS[-1])
    for bad in (None, "", "id@example.org", "a" * 129, []):
        for action in ACTIONS:
            monitor.denied(workspace=bad, account="x", action=action)
    assert not caplog.records
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda a: monitor.denied(**IDENTITY, action=a), ACTIONS * 30))
    (event,) = [json.loads(r.getMessage()) for r in caplog.records]
    assert set(event) == {
        "event",
        "service",
        "at",
        "id",
        "actions",
        "count",
        "group",
        "window_seconds",
    }
    assert event["event"] == "paxarc.permission_probe"
    assert event["actions"] == sorted(ACTIONS)
    assert event["count"] == 4 and event["window_seconds"] == 60
    assert event["group"] == monitor.group_id(**IDENTITY)
    assert "private" not in caplog.text and "secret" not in caplog.text
    assert event["group"] != PermissionMonitor(
        service="test", actions=ACTIONS
    ).group_id(**IDENTITY)


def test_sliding_expiry_and_cooldown(clock, caplog):
    monitor = PermissionMonitor(service="test", actions=ACTIONS, threshold=2)

    def report(at, action):
        clock.return_value = at
        monitor.denied(**IDENTITY, action=action)

    report(0, ACTIONS[0])
    report(60, ACTIONS[1])
    report(110, ACTIONS[1])
    assert not caplog.records
    report(125, ACTIONS[2])
    assert len(caplog.records) == 1
    report(184, ACTIONS[0])
    report(185, ACTIONS[3])
    assert len(caplog.records) == 1
    report(186, ACTIONS[2])
    assert len(caplog.records) == 2


def test_bounded_state_and_alert_volume(clock, caplog):
    monitor = PermissionMonitor(service="test", actions=ACTIONS, threshold=2)
    for i in range(1025):
        monitor.denied(workspace="ws", account=str(i), action=ACTIONS[0])
    assert len(monitor._recent) == 1024
    monitor.denied(workspace="ws", account="0", action=ACTIONS[1])
    assert not caplog.records
    for i in range(65):
        for action in ACTIONS[:2]:
            monitor.denied(workspace="new", account=str(i), action=action)
    assert len(caplog.records) == len(monitor._cooldowns) == 60
    clock.return_value = 60
    for action in ACTIONS[:2]:
        monitor.denied(**IDENTITY, action=action)
    assert len(caplog.records) == 61 and not monitor._recent


def test_monitor_rejects_bad_config_and_isolates_log_failure(monkeypatch):
    for override in (
        {"actions": ["a", "a"]},
        {"actions": ["a", "/b"]},
        {"actions": ["a"] * 33},
        {"threshold": 5},
        {"threshold": True},
        {"actions": "abcd"},
        {"webhook": "http://invalid"},
    ):
        with pytest.raises(ValueError):
            PermissionMonitor(
                **{"service": "test", "actions": ACTIONS, "threshold": 2, **override}
            )
    monitor = PermissionMonitor(service="test", actions=ACTIONS)
    monkeypatch.setattr(Alerts, "_log", MagicMock(side_effect=OSError))
    for action in ACTIONS:
        assert monitor.denied(**IDENTITY, action=action) is None
