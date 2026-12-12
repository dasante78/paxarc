import asyncio
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from threading import Event as Gate

import pytest

from paxarc import (
    Event,
    Guard,
    Pipeline,
    Policy,
    Signal,
    SignalSchema,
    Stage,
    Statistics,
)
from paxarc.durable import SQLiteInbox

EVENT = Event(
    1,
    "hidden-actor",
    "/hidden-route",
    403,
    100,
    2,
    "ownership",
    "hidden-action",
    signals={"region": "hidden-log"},
)
SCHEMA = SignalSchema(
    (
        Signal("tier", "str"),
        Signal("batch", "str", ("remote",)),
        Signal("region", "str", ("log",)),
        Signal("category", "str", ("local", "remote")),
    )
)
VALUES = {
    "tier": "local-only",
    "batch": "remote-only",
    "region": "hidden-value",
    "category": "hidden-unapproved",
}


class Capture:
    def __init__(self, label="normal"):
        self.calls = []
        self.label = label

    def analyze(self, signals, prompt):
        self.calls.append(signals)
        if not self.label:
            raise ValueError("hidden-error")
        return self.label


@pytest.fixture
def path(tmp_path):
    return tmp_path / "queue.db"


@pytest.fixture
def clock(monkeypatch):
    now = [1000]
    monkeypatch.setattr("paxarc.durable.time", lambda: now[0])
    return now


def test_restart_permissions_and_minimized_results(path):
    options = {"persist_fields": ("tier", "batch", "region"), "allow_remote": True}
    q = SQLiteInbox(path, **options)
    local, remote = Capture(), Capture()
    pipeline = Pipeline(
        (
            Stage("1", "local", local, prompt="hidden-prompt"),
            Stage("2", "remote", remote, destination="remote"),
        )
    )
    assert q.submit(EVENT, VALUES, SCHEMA, 45)
    assert not local.calls and not remote.calls
    data = path.read_bytes()
    assert b"hidden-" not in data and b"local-only" in data and b"remote-only" in data
    result = asyncio.run(SQLiteInbox(path, **options).drain(pipeline))
    core = {
        "requests": 100,
        "failures": 2,
        "status": 403,
        "sensitive": True,
        "window": 45,
    }
    assert local.calls == [core | {"tier": "local-only"}]
    assert remote.calls == [core | {"batch": "remote-only"}]
    assert SQLiteInbox(path).results() == result
    assert q.pending == 0
    for marker in (b"hidden-", b"local-only", b"remote-only"):
        assert marker not in path.read_bytes()


def test_remote_requires_both_permissions_and_worker_may_restrict_fields(path):
    q = SQLiteInbox(path, persist_fields=("tier", "batch"))
    q.submit(replace(EVENT, reason="hidden-reason"), VALUES, SCHEMA)
    assert b"remote-only" not in path.read_bytes()
    assert b"hidden-" not in path.read_bytes()
    capture = Capture()
    pipeline = Pipeline((Stage("2", "stub", capture, destination="remote"),))
    with pytest.raises(ValueError, match="allow_remote"):
        asyncio.run(q.drain(pipeline))
    assert asyncio.run(SQLiteInbox(path, allow_remote=True).drain(pipeline)) == ()
    assert q.pending == 1 and not capture.calls
    (case,) = asyncio.run(
        SQLiteInbox(path).drain(Pipeline((Stage("1", "stub", capture),)))
    )
    assert case[0].evidence == ("unknown_reason",)
    assert "tier" not in capture.calls[0]


def test_guard_defaults_and_validation(path):
    q = SQLiteInbox(path)
    guard = Guard(
        Policy(mode="protect"),
        inbox=q,
        denied=lambda scope: True,
        signal_schema=SCHEMA,
        signal_provider=lambda scope: VALUES,
    )
    scope = {"path": "/hidden-route"}
    guard.record(*guard.begin(scope), True, 403, scope=scope)
    assert guard.events[-1].action == "block" and q.pending == 1
    assert all(value.encode() not in path.read_bytes() for value in VALUES.values())
    assert not q.submit(replace(EVENT, reason="normal"))
    assert not q.submit(replace(EVENT, reason="reset"))
    with pytest.raises(ValueError):
        q.submit(EVENT, {"batch": True}, SCHEMA)
    with pytest.raises(ValueError):
        q.submit(EVENT, window=False)
    with pytest.raises(ValueError):
        q.results(limit=0)
    with pytest.raises(ValueError):
        asyncio.run(q.drain(Pipeline(()), limit=10001))
    with pytest.raises(TypeError):
        asyncio.run(q.drain(object()))
    (result,) = asyncio.run(q.drain(Pipeline((Stage("1", "volume", Statistics()),))))
    assert [f.label for f in result] == ["suspicious", "normal"]


def test_fifo_bounds_and_expiry(path, clock):
    q = SQLiteInbox(
        path, max_pending=3, max_results=2, flagged_only=False, retention_seconds=10
    )
    for reason in ("normal", "auth_failure", "ownership"):
        assert q.submit(replace(EVENT, reason=reason))
    assert not q.submit(EVENT)
    assert SQLiteInbox(path).dropped == 1
    first = asyncio.run(q.drain(Pipeline(()), limit=1))
    assert first[0][0].label == "normal" and q.pending == 2
    clock[0] += 8
    rest = asyncio.run(q.drain(Pipeline(())))
    assert [case[0].evidence for case in rest] == [("auth_failure",), ("ownership",)]
    assert q.results() == rest[::-1] and q.results(limit=1) == rest[-1:]
    assert q.submit(EVENT)
    clock[0] += 2
    q.prune()
    assert not q.results() and q.pending == 1
    clock[0] += 8
    assert not asyncio.run(q.drain(Pipeline(())))
    assert q.pending == 0 and q.dropped == 2


@pytest.mark.parametrize("attempts", [1, 3])
def test_unavailable_retry_and_cap(path, clock, attempts):
    q = SQLiteInbox(path, max_attempts=attempts, backoff_seconds=5)
    q.submit(EVENT)
    capture = Capture(None)
    pipeline = Pipeline((Stage("2", "stub", capture),))
    for n in range(attempts - 1):
        assert asyncio.run(q.drain(pipeline)) == ()
        assert q.pending == 1 and not q.results()
        clock[0] += 5 * (2**n) - 1
        assert asyncio.run(SQLiteInbox(path).drain(pipeline)) == ()
        assert len(capture.calls) == n + 1
        clock[0] += 1
    (case,) = asyncio.run(q.drain(pipeline))
    assert case[1].evidence == ("review_failed",)
    assert len(capture.calls) == attempts
    assert q.pending == 0 and q.results() == (case,) and q.dropped == 0
    assert b"hidden-error" not in path.read_bytes()


def test_concurrent_workers_lease_reclaim_and_late_completion(path, clock):
    started, release = Gate(), Gate()

    class Blocked:
        def analyze(self, signals, prompt):
            started.set()
            release.wait(5)
            return "uncertain"

    async def race():
        a = SQLiteInbox(path, max_attempts=2, lease_seconds=10, max_pending=1)
        b = SQLiteInbox(path, max_attempts=2, lease_seconds=10, max_pending=1)
        a.submit(EVENT)
        slow = asyncio.create_task(
            a.drain(Pipeline((Stage("1", "slow", Blocked()),), timeout=6))
        )
        try:
            assert await asyncio.to_thread(started.wait, 2)
            assert b.pending == 1 and not b.submit(EVENT)
            assert await b.drain(Pipeline(())) == ()
            clock[0] += 10
            result = await b.drain(Pipeline(()))
            assert len(result) == 1
        finally:
            release.set()
        assert await slow == ()
        assert a.pending == 0 and a.results() == result

    asyncio.run(race())


def test_failed_result_insert_rolls_back_input_deletion(path, clock):
    q = SQLiteInbox(path, lease_seconds=10, max_attempts=2)
    q.submit(EVENT)
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER stop BEFORE INSERT ON results BEGIN
                      SELECT RAISE(ABORT, 'synthetic'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            asyncio.run(q.drain(Pipeline(())))
        db.execute("DROP TRIGGER stop")
    assert q.pending == 1 and q.results() == ()
    clock[0] += 10
    assert len(asyncio.run(SQLiteInbox(path).drain(Pipeline(())))) == 1
    assert not q.pending


def test_abandoned_final_lease_is_bounded(path, clock):
    q = SQLiteInbox(path, lease_seconds=10)
    q.submit(EVENT)
    assert q._claim(False)
    clock[0] += 10
    assert not asyncio.run(q.drain(Pipeline(())))
    assert q.dropped == 1 and q.pending == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_private_file(path):
    SQLiteInbox(path)
    assert path.stat().st_mode & 0o077 == 0
    link = path.with_suffix(".link")
    link.symlink_to(path)
    with pytest.raises(PermissionError):
        SQLiteInbox(link)
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        SQLiteInbox(path)


@pytest.mark.parametrize(
    "options",
    [
        {"max_pending": 0},
        {"max_attempts": 11},
        {"max_results": 10001},
        {"backoff_seconds": False},
        {"lease_seconds": 0},
        {"retention_seconds": -1},
        {"persist_fields": ("actor",)},
        {"allow_remote": 1},
        {"flagged_only": None},
    ],
)
def test_invalid_settings(path, options):
    with pytest.raises(ValueError):
        SQLiteInbox(path, **options)
    assert not path.exists()


def test_refuse_unrelated_database(path):
    path.touch(mode=0o600)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE existing (value TEXT)")
        with pytest.raises(ValueError, match="dedicated"):
            SQLiteInbox(path)
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [
            ("existing",)
        ]


def test_competing_claims_and_submissions(path):
    from concurrent.futures import ThreadPoolExecutor

    a, b = SQLiteInbox(path, max_pending=10), SQLiteInbox(path, max_pending=10)
    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = list(pool.map(lambda q: q.submit(EVENT), [a, b] * 10))
    assert sum(accepted) == a.pending == b.dropped == 10

    async def compete():
        return await asyncio.gather(a.drain(Pipeline(())), b.drain(Pipeline(())))

    left, right = asyncio.run(compete())
    assert len(left) + len(right) == len(b.results()) == 10
    assert a.pending == 0


def test_existing_only(tmp_path):
    file = tmp_path / "local.db"
    with pytest.raises(FileNotFoundError):
        SQLiteInbox(file, create=False)
    assert not file.exists()
    file.touch(mode=0o600)
    with pytest.raises(ValueError):
        SQLiteInbox(file, create=False)
    SQLiteInbox(file)
    assert SQLiteInbox(file, create=False).pending == 0


def test_local_writer_turns_share_one_deadline_and_recover(path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from paxarc import durable

    a, b = SQLiteInbox(path), SQLiteInbox(path)
    monkeypatch.setattr(durable, "_BUSY_SECONDS", 0.02)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with a._transaction():
            with pytest.raises(
                sqlite3.OperationalError, match="Local inbox writer busy"
            ):
                pool.submit(b.submit, EVENT).result(timeout=2)
        assert pool.submit(b.submit, EVENT).result(timeout=2)
    assert a.pending == 1


def test_other_sqlite_writer_cannot_cause_partial_submission(path, monkeypatch):
    from paxarc import durable

    queue = SQLiteInbox(path)
    monkeypatch.setattr(durable, "_BUSY_SECONDS", 0.02)
    with closing(sqlite3.connect(path)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            queue.submit(EVENT)
        other.rollback()
    assert queue.pending == 0
    assert queue.submit(EVENT)
