"""Optional single-host SQLite handoff for explicit, advisory pipeline runs."""

import asyncio
import json
import os
import secrets
import sqlite3
import stat
from collections import deque
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Condition, Lock
from time import monotonic, time
from weakref import WeakValueDictionary

from .engine import Event
from .findings import Finding
from .pipeline import Pipeline, _guard_finding
from .signals import Signal, SignalSchema

_DB_ID = int.from_bytes(b"PAX1", "big")


_BUSY_SECONDS = 0.25


class _WriterQueue:
    """Prevent consecutive submissions from starving an older local writer."""

    def __init__(self):
        self.condition = Condition()
        self.waiters = deque()

    @contextmanager
    def turn(self):
        ticket = object()
        deadline = monotonic() + _BUSY_SECONDS
        with self.condition:
            self.waiters.append(ticket)
        try:
            with self.condition:
                ready = self.condition.wait_for(
                    lambda: self.waiters[0] is ticket,
                    timeout=max(0, deadline - monotonic()),
                )
                if not ready:
                    raise sqlite3.OperationalError("Local inbox writer busy")
            yield max(0, deadline - monotonic())
        finally:
            with self.condition:
                self.waiters.remove(ticket)
                self.condition.notify_all()


def _reset_queues():
    global _queues, _queues_lock
    _queues = WeakValueDictionary()
    _queues_lock = Lock()


_reset_queues()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_queues)


def _writer_queue(uri):
    with _queues_lock:
        queue = _queues.get(uri)
        if queue is None:
            queue = _queues[uri] = _WriterQueue()
        return queue


def _bounded(value, maximum=10000):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"Expected an integer between 1 and {maximum}")
    return value


def _prepare(path, *, create=True):
    if not os.fspath(path) or os.fspath(path) == ":memory:":
        raise ValueError("Expected a persistent database path")
    path = Path(path).absolute()
    if create:
        try:
            path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or (
        os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)
    ):
        raise PermissionError("Expected a private, owner-only SQLite file")
    # Open only the pre-created file. Never silently recreate a missing database.
    return path.as_uri() + "?mode=rw"


class SQLiteInbox:
    """Bounded local queue. See docs/durable.md for permission and retry semantics."""

    def __init__(
        self,
        path: str | os.PathLike,
        *,
        create: bool = True,
        max_pending: int = 256,
        flagged_only: bool = True,
        persist_fields: tuple[str, ...] = (),
        allow_remote: bool = False,
        max_results: int = 256,
        retention_seconds: int = 86400,
        lease_seconds: int = 120,
        max_attempts: int = 1,
        backoff_seconds: int = 5,
    ):
        if any(type(v) is not bool for v in (create, flagged_only, allow_remote)):
            raise ValueError("Expected boolean permissions")
        if type(persist_fields) is not tuple or len(persist_fields) > 32:
            raise ValueError("Expected a tuple of up to 32 signal names")
        # Use the same name and uniqueness checks as the signal schema.
        SignalSchema(tuple(Signal(name, "bool") for name in persist_fields))
        self._fields = frozenset(persist_fields)
        self._flagged_only = flagged_only
        self._remote = allow_remote
        self._capacity = _bounded(max_pending)
        self._results = _bounded(max_results)
        self._retention = _bounded(retention_seconds, 2592000)
        self._lease = _bounded(lease_seconds, 86400)
        self._attempts = _bounded(max_attempts, 10)
        self._backoff = _bounded(backoff_seconds, 3600)
        self._uri = _prepare(path, create=create)
        with self._transaction(initialize=create):
            pass

    @contextmanager
    def _transaction(self, *, initialize=False):
        # A short write transaction serializes claim, expiry and capacity checks
        # across processes. Never hold a connection while awaiting a reviewer.
        with (
            _writer_queue(self._uri).turn() as remaining,
            closing(sqlite3.connect(self._uri, timeout=remaining, uri=True)) as db,
            db,
        ):
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            identifier = db.execute("PRAGMA application_id").fetchone()[0]
            if identifier != _DB_ID:
                if (
                    not initialize
                    or identifier
                    or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                ):
                    raise ValueError("Expected a dedicated Paxarc inbox database")
                db.execute(f"PRAGMA application_id = {_DB_ID}")
                db.execute("""CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY, payload TEXT NOT NULL, remote INTEGER,
                    expires REAL, ready REAL, token TEXT, attempts INTEGER,
                    max_attempts INTEGER, backoff INTEGER)""")
                db.execute("""CREATE TABLE results (
                    id INTEGER PRIMARY KEY, findings TEXT NOT NULL, expires REAL)""")
                db.execute("CREATE TABLE stats (dropped INTEGER)")
                db.execute("INSERT INTO stats VALUES (0)")
                db.execute("CREATE INDEX job_expiry ON jobs(expires)")
                db.execute(
                    "CREATE INDEX final_lease ON jobs(ready) WHERE attempts >= max_attempts"
                )
                db.execute("CREATE INDEX result_expiry ON results(expires)")
            now = time()
            expired = db.execute(
                """DELETE FROM jobs WHERE expires <= ?
                   OR (ready <= ? AND attempts >= max_attempts)""",
                (now, now),
            ).rowcount
            if expired:
                db.execute("UPDATE stats SET dropped = dropped + ?", (expired,))
            db.execute("DELETE FROM results WHERE expires <= ?", (now,))
            yield db, now

    def prune(self) -> None:
        """Remove expired inputs and results, even when no work is scheduled."""
        with self._transaction():
            pass

    @property
    def pending(self) -> int:
        with self._transaction() as (db, _):
            return db.execute("SELECT count(*) FROM jobs").fetchone()[0]

    @property
    def dropped(self) -> int:
        with self._transaction() as (db, _):
            return db.execute("SELECT dropped FROM stats").fetchone()[0]

    def submit(self, event: Event, values=None, schema=None, window: int = 60) -> bool:
        if event.reason == "reset" or (self._flagged_only and event.reason == "normal"):
            return False
        if type(event.reason) is not str or type(event.route) is not str:
            raise ValueError("Expected string route and reason")
        if any(
            type(n) is not int or not 0 <= n < 2**63
            for n in (event.requests, event.failures, event.status)
        ):
            raise ValueError("Invalid event counters or status")
        schema = SignalSchema() if schema is None else schema
        checked = schema.validate({} if values is None else values)
        fields = []
        for field in schema.fields:
            if field.name in self._fields and field.name in checked:
                targets = tuple(
                    d
                    for d in field.destinations
                    if d == "local" or (d == "remote" and self._remote)
                )
                if targets:
                    fields.append(Signal(field.name, field.kind, targets))
        # Unknown reasons reduce to a fixed code. Never serialize the Event.
        payload = json.dumps(
            {
                "reason": _guard_finding(event).evidence[0],
                "sensitive": event.route != "*",
                "status": event.status,
                "requests": event.requests,
                "failures": event.failures,
                "window": _bounded(window, 3600),
                "schema": SignalSchema(tuple(fields)).to_dict(),
                "values": {f.name: checked[f.name] for f in fields},
            }
        )
        with self._transaction() as (db, now):
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0] >= self._capacity:
                db.execute("UPDATE stats SET dropped = dropped + 1")
                return False
            db.execute(
                """INSERT INTO jobs
                   (payload, remote, expires, ready, attempts, max_attempts, backoff)
                   VALUES (?, ?, ?, ?, 0, ?, ?)""",
                (
                    payload,
                    self._remote,
                    now + self._retention,
                    now,
                    self._attempts,
                    self._backoff,
                ),
            )
            return True

    def _claim(self, remote):
        with self._transaction() as (db, now):
            row = db.execute(
                """SELECT id, payload FROM jobs WHERE ready <= ? AND remote >= ?
                   ORDER BY id LIMIT 1""",
                (now, remote),
            ).fetchone()
            if row is None:
                return None
            key, payload = row
            token = secrets.token_hex(16)
            db.execute(
                """UPDATE jobs SET token = ?, ready = ?, attempts = attempts + 1
                   WHERE id = ?""",
                (token, now + self._lease, key),
            )
            return key, token, payload

    def _finish(self, key, token, findings):
        with self._transaction() as (db, now):
            row = db.execute(
                """SELECT attempts, max_attempts, backoff, expires FROM jobs
                   WHERE id = ? AND token = ? AND ready > ?""",
                (key, token, now),
            ).fetchone()
            if row is None:
                return False  # Lease expired, possibly already reclaimed.
            attempts, maximum, backoff, expires = row
            if attempts < maximum and any(
                f.label == "unavailable" for f in findings[1:]
            ):
                delay = min(3600, backoff * 2 ** (attempts - 1))
                db.execute(
                    "UPDATE jobs SET token = NULL, ready = ? WHERE id = ?",
                    (now + delay, key),
                )
                return False
            db.execute("DELETE FROM jobs WHERE id = ?", (key,))
            db.execute(
                "INSERT INTO results (findings, expires) VALUES (?, ?)",
                (json.dumps([f.to_dict() for f in findings]), expires),
            )
            db.execute(
                """DELETE FROM results WHERE id <=
                   (SELECT id FROM results ORDER BY id DESC LIMIT 1 OFFSET ?)""",
                (self._results,),
            )
            return True

    def results(self, *, limit: int = 32) -> tuple[tuple[Finding, ...], ...]:
        """Read terminal findings in reverse completion order without consuming them."""
        with self._transaction() as (db, _):
            rows = db.execute(
                "SELECT findings FROM results ORDER BY id DESC LIMIT ?",
                (_bounded(limit),),
            ).fetchall()
        return tuple(
            tuple(Finding.from_dict(f) for f in json.loads(data)) for (data,) in rows
        )

    async def drain(
        self, pipeline: Pipeline, *, limit: int = 32
    ) -> tuple[tuple[Finding, ...], ...]:
        """Attempt up to limit eligible jobs. Return only committed terminal results."""
        _bounded(limit)
        if not isinstance(pipeline, Pipeline):
            raise TypeError("Expected a Pipeline")
        remote = any(stage.destination == "remote" for stage in pipeline.stages)
        if remote and not self._remote:
            raise ValueError("Remote stages require allow_remote=True")
        results = []
        for _ in range(limit):
            job = await asyncio.to_thread(self._claim, remote)
            if job is None:
                break
            key, token, data = job
            payload = json.loads(data)
            schema = SignalSchema.from_dict(payload.pop("schema"))
            values = schema.validate(payload.pop("values"))
            window = payload.pop("window")
            route = "sensitive" if payload.pop("sensitive") else "*"
            event = Event(timestamp=0, actor="", route=route, action="", **payload)
            findings = await pipeline.run(
                event,
                values={k: v for k, v in values.items() if k in self._fields},
                schema=schema,
                window=window,
            )
            if await asyncio.to_thread(self._finish, key, token, findings):
                results.append(findings)
        return tuple(results)
