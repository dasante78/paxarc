import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest

from paxarc import VolumeMonitor

USER = {"account": "private-user", "workspace": "private-workspace"}


def test_grouping_and_delivery(caplog, monkeypatch):
    monitor = VolumeMonitor(service="reports", count_limit=3, byte_limit=50)
    delivered = []
    monkeypatch.setattr(
        monitor._alerts, "_enqueue", lambda event, raw: delivered.append(raw)
    )
    for bad in [None, "20", False, -1, 0.1, 2**50 + 1]:
        monitor.completed(**USER, bytes_sent=bad)
    monitor.completed(**USER, bytes_sent=20)
    monitor.completed(workspace="other", account=USER["account"], bytes_sent=30)
    monitor.completed(workspace=USER["workspace"], account="other", bytes_sent=30)
    monitor.completed(workspace="", account="other", bytes_sent=1000)
    assert not delivered
    monitor.completed(**USER, bytes_sent=30)
    monitor.completed(**USER, bytes_sent=30)
    for _ in range(3):
        monitor.completed(workspace="other", account="other", bytes_sent=0)
    assert len(delivered) == 2
    record = json.loads(delivered[0])
    assert record["group"] == monitor.group_id(**USER)
    assert record["event"] == "paxarc.bulk_access"
    assert (record["count"], record["bytes_sent"]) == (2, 50)
    assert json.loads(delivered[1])["count"] == 3
    assert "private" not in caplog.text
    assert [r.message for r in caplog.records] == delivered


def test_expiry_cooldown_and_concurrency(caplog, monkeypatch):
    clock = MagicMock()
    monkeypatch.setattr("paxarc.volume.time", clock)
    monitor = VolumeMonitor(service="example", count_limit=2)
    for now in [0, 60, 119, 120, 178]:
        clock.monotonic.return_value = now
        monitor.completed(**USER, bytes_sent=1)
    assert len(caplog.records) == 1
    clock.monotonic.return_value = 179
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: monitor.completed(**USER, bytes_sent=1), range(64)))
    assert len(caplog.records) == 2


def test_volume_limits(caplog):
    for bad in [True, 0, 2**54]:
        with pytest.raises(ValueError):
            VolumeMonitor(service="lab", count_limit=bad)
        with pytest.raises(ValueError):
            VolumeMonitor(service="lab", byte_limit=bad)
    monitor = VolumeMonitor(service="lab", count_limit=2)
    for i in range(1100):
        monitor.completed(workspace="one", account=str(i), bytes_sent=1)
    assert len(monitor._recent) == 1024
    for i in range(1000, 1100):
        monitor.completed(workspace="one", account=str(i), bytes_sent=1)
    assert len(caplog.records) == 60
