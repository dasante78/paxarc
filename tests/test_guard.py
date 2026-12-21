from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI

from paxarc import SessionGuard, install_decoy
from paxarc.alerts import Alerts

SCOPE = {"workspace": "work", "account": "member", "client": "session"}
CONFIG = {
    "service": "fixture",
    "actions": ["one", "two"],
    "threshold": 2,
    "identify": lambda r: r,
}


def collect(guard, scope=SCOPE):
    guard._observe(guard._job_owner(scope), job_id="synthetic")


@pytest.fixture
def clock(monkeypatch):
    fake = MagicMock()
    fake.monotonic.return_value = 0
    monkeypatch.setattr("paxarc.guard.time", fake)
    return fake.monotonic


@pytest.mark.parametrize("job_first", [True, False])
def test_boundaries_and_recovery(clock, job_first):
    guard = SessionGuard(**CONFIG, mode="enforce")
    if job_first:
        collect(guard)
    else:
        guard.denied(SCOPE, "one")
    clock.return_value = 60
    guard.denied(SCOPE, "two")
    if job_first:
        guard.denied(SCOPE, "one")
    else:
        collect(guard)
    assert not guard.blocked(SCOPE)
    if job_first:
        collect(guard)
    else:
        guard.denied(SCOPE, "one")
    assert guard.blocked(SCOPE)
    for key in SCOPE:
        assert not guard.blocked({**SCOPE, key: "another"})
    clock.return_value = 359.9
    guard.denied(SCOPE, "one")
    collect(guard)
    assert guard.blocked(SCOPE)
    clock.return_value = 360
    assert not guard.blocked(SCOPE)
    guard.denied(SCOPE, "two")
    assert not guard.blocked(SCOPE)
    guard.denied(SCOPE, "one")
    collect(guard)
    assert guard.blocked(SCOPE)
    assert guard.release(**SCOPE)
    assert not guard.release(**SCOPE)
    assert not guard.blocked(SCOPE)


def test_guard_configuration_and_failing_lookup(caplog):
    with pytest.raises(ValueError):
        SessionGuard(**CONFIG, mode="true")
    guard = SessionGuard(**CONFIG)
    with pytest.raises(TypeError):
        install_decoy(FastAPI(), path="/fixture", service="fixture", guard=guard)
    guard.denied(None, "one")
    assert not guard.blocked(None)
    assert not guard.blocked(None)
    assert len(caplog.records) == 1

    def fail(_):
        raise ValueError("private")

    guard = SessionGuard(**{**CONFIG, "identify": fail}, mode="enforce")
    assert guard.blocked(SCOPE)
    assert "private" not in caplog.text
    with pytest.raises(ValueError):
        guard.release(**{**SCOPE, "client": ""})


def test_capacity_keeps_existing_restrictions_and_log_failure_is_safe(monkeypatch):
    monkeypatch.setattr(Alerts, "signal", MagicMock(side_effect=OSError))
    guard = SessionGuard(**CONFIG, mode="enforce")
    for i in range(513):
        identity = {**SCOPE, "client": str(i)}
        collect(guard, identity)
        guard.denied(identity, "one")
        guard.denied(identity, "two")
    assert not guard.blocked(identity)
    assert guard.blocked({**SCOPE, "client": "0"})
    for i in range(1025):
        guard.denied({**SCOPE, "client": "new" + str(i)}, "one")
    assert len(guard._pending) == 1024 and len(guard._active) == 512
    assert guard.blocked({**SCOPE, "client": "0"})


def test_concurrent_matches(clock, caplog):
    guard = SessionGuard(**CONFIG, mode="enforce")
    collect(guard)
    guard.denied(SCOPE, "one")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: guard.denied(SCOPE, "two"), range(12)))
        assert all(pool.map(lambda _: guard.blocked(SCOPE), range(12)))
    assert caplog.text.count("paxarc.contain_start") == 1
    assert caplog.text.count("paxarc.contain_block") == 1
