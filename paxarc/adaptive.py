"""Operator-controlled, single-host restrictions for trusted business scopes."""

import json
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from hashlib import blake2s
from pathlib import Path
from time import time

from .durable import _bounded, _prepare, _writer_queue
from .findings import Finding

_APP_ID = int.from_bytes(b"PAD1", "big")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

# A scope digest includes operation. Scope '' is reserved for operation-wide caps.
_TABLES = (
    "CREATE TABLE config (secret BLOB, settings TEXT, version INTEGER)",
    """CREATE TABLE counters (
        scope TEXT, start INTEGER, requests INTEGER, successes INTEGER,
        PRIMARY KEY(scope,start))""",
    "CREATE INDEX counter_age ON counters(start)",
    """CREATE TABLE limits (
        operation TEXT, scope TEXT, cap INTEGER, version INTEGER,
        PRIMARY KEY(operation,scope))""",
    """CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, operation TEXT,
        timestamp INTEGER, start INTEGER, status INTEGER, requests INTEGER,
        failures INTEGER, reason TEXT, action TEXT, retry INTEGER,
        window INTEGER, version INTEGER)""",
    "CREATE INDEX event_time ON events(timestamp)",
    "CREATE INDEX event_scope ON events(scope)",
    """CREATE TABLE incidents (
        id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, operation TEXT,
        start INTEGER, reason TEXT, state TEXT, count INTEGER, baseline REAL,
        event_id INTEGER, created INTEGER, expires INTEGER, version INTEGER,
        UNIQUE(scope,start))""",
    "CREATE INDEX incident_expiry ON incidents(state,expires)",
    "CREATE INDEX incident_age ON incidents(created)",
    "CREATE UNIQUE INDEX one_hold ON incidents(scope) WHERE state='active'",
    """CREATE TABLE history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp INTEGER, action TEXT,
        operation TEXT, scope TEXT, incident_id INTEGER, version INTEGER,
        previous_cap INTEGER, cap INTEGER)""",
    "CREATE INDEX history_time ON history(timestamp)",
)


def _settings(mode, threshold, window, ttl, retention):
    if type(mode) is not str or mode not in ("observe", "approval", "auto"):
        raise ValueError("Expected observe, approval or auto")
    settings = {
        "mode": mode,
        "threshold": _bounded(threshold, 100000),
        "window": _bounded(window, 3600),
        "ttl": _bounded(ttl, 3600),
        "retention": _bounded(retention, 2592000),
    }
    if retention < max(window, ttl):
        raise ValueError("Retention must cover the window and restriction lifetime")
    return settings


def _name(value):
    if type(value) is not str or not _NAME.fullmatch(value):
        raise ValueError("Expected an operation name of up to 64 ASCII characters")
    return value


def _scope_hash(secret, tenant, actor, operation):
    for item in (tenant, actor):
        if type(item) is not str or not item.strip() or len(item.encode()) > 256:
            raise ValueError("Expected a tenant and actor of 1–256 bytes")
    key = json.dumps([tenant, actor, operation], separators=(",", ":")).encode()
    return blake2s(key, key=secret, digest_size=16).hexdigest()


def _tenant_hash(secret, tenant, operation):
    # Separate digest namespace from the individual actor counter.
    return "team:" + _scope_hash(secret, tenant, "*", operation)


def _one(db, query, args=()):
    row = db.execute(query, args).fetchone()
    if row is None:
        raise ValueError("Record missing or no longer retained")
    return dict(row)


def _version(db):
    return db.execute("SELECT version FROM config").fetchone()[0]


def _audit(
    db,
    now,
    action,
    operation,
    scope,
    incident_id=None,
    *,
    changed=False,
    previous_cap=None,
    cap=None,
):
    if changed:
        db.execute("UPDATE config SET version=version+1")
    version = _version(db)
    db.execute(
        "INSERT INTO history VALUES(NULL,?,?,?,?,?,?,?,?)",
        (now, action, operation, scope, incident_id, version, previous_cap, cap),
    )
    return version


def _incident(db, key):
    return _one(db, "SELECT * FROM incidents WHERE id=?", (_bounded(key, 2**63 - 1),))


class Defense:
    """Optional persistent behavior windows, scoped limits and reversible holds.

    A separate file is required per application. Read docs/adaptive.md before
    enabling automatic restrictions. Never derive scopes from unverified input.
    """

    # Keep file I/O and SQLite lock waits off the asyncio event loop.
    offload = True

    def __init__(
        self,
        path,
        *,
        mode="approval",
        threshold=10,
        window=60,
        ttl=120,
        retention=86400,
        clock=time,
        create=True,
    ):
        if type(create) is not bool or not callable(clock):
            raise TypeError("Expected a boolean create flag and a callable clock")
        settings = _settings(mode, threshold, window, ttl, retention)
        directory = Path(path).parent
        if create:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or (
            os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o022)
        ):
            raise PermissionError(
                "Use a trusted directory owned by the application user"
            )
        self._uri = _prepare(path, create=create)
        if Path(path).lstat().st_nlink != 1:
            raise PermissionError("Expected a database with no additional links")
        self._clock = clock
        with self._connection() as db:
            identifier = db.execute("PRAGMA application_id").fetchone()[0]
            if identifier != _APP_ID:
                if (
                    not create
                    or identifier
                    or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                ):
                    raise ValueError("Expected a dedicated Paxarc defense database")
                db.execute(f"PRAGMA application_id = {_APP_ID}")
                for statement in _TABLES:
                    db.execute(statement)
                db.execute(
                    "INSERT INTO config VALUES (?,?,0)",
                    (secrets.token_bytes(32), json.dumps(settings)),
                )
            config = _one(db, "SELECT secret, settings FROM config")
            self._secret = config["secret"]
            if type(self._secret) is not bytes or len(self._secret) != 32:
                raise ValueError("Invalid defense store key")
            try:
                self._settings = _settings(**json.loads(config["settings"]))
            except (ValueError, TypeError, RecursionError):
                raise ValueError("Invalid stored defense settings") from None
            if create and self._settings != settings:
                raise ValueError("Existing defense configuration differs")
        self.mode = self._settings["mode"]
        self.window = self._settings["window"]
        self.threshold = self._settings["threshold"]
        self.ttl = self._settings["ttl"]
        self.retention = self._settings["retention"]

    @contextmanager
    def _connection(self):
        with (
            _writer_queue(self._uri).turn() as remaining,
            closing(sqlite3.connect(self._uri, uri=True, timeout=remaining)) as db,
            db,
        ):
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @contextmanager
    def _transaction(self):
        with self._connection() as db:
            # A replaced database must not inherit another guard's settings.
            if _one(db, "SELECT secret FROM config")["secret"] != self._secret:
                raise ValueError("Defense database changed")
            now = int(self._clock())
            while expired := db.execute(
                "SELECT * FROM incidents WHERE state IN ('active','pending') AND expires<=? LIMIT 128",
                (now,),
            ).fetchall():
                for row in expired:
                    self._transition(db, now, row, "expired")
            cutoff = now - self.retention
            db.execute("DELETE FROM events WHERE timestamp<=?", (cutoff,))
            db.execute("DELETE FROM history WHERE timestamp<=?", (cutoff,))
            db.execute("DELETE FROM counters WHERE start<=?", (cutoff,))
            db.execute(
                "DELETE FROM incidents WHERE created<=? AND state!='active'", (cutoff,)
            )
            yield db, now

    def _count(self, db, now, key):
        counter = db.execute(
            "SELECT start, requests FROM counters WHERE scope=? AND start>? ORDER BY start DESC LIMIT 1",
            (key, now - self.window),
        ).fetchone()
        if counter is None:
            start, requests = now, 1
            db.execute("INSERT INTO counters VALUES(?,?,1,0)", (key, now))
        else:
            start, requests = counter["start"], counter["requests"] + 1
            db.execute(
                "UPDATE counters SET requests=? WHERE scope=? AND start=?",
                (requests, key, start),
            )
        return start, requests

    def before(self, scope, *, enforce):
        """Account for one attempt before calling a handler, independent of response."""
        if type(scope) is not dict or set(scope) != {"tenant", "actor", "operation"}:
            raise ValueError("Expected tenant, actor and operation")
        if type(enforce) is not bool:
            raise TypeError("Expected a boolean enforcement flag")
        operation = _name(scope["operation"])
        key = _scope_hash(self._secret, scope["tenant"], scope["actor"], operation)
        with self._transaction() as (db, now):
            team = _tenant_hash(self._secret, scope["tenant"], operation)
            start, requests = self._count(db, now, key)
            team_start, team_requests = self._count(db, now, team)
            team_cap = db.execute(
                "SELECT cap FROM limits WHERE operation=? AND scope=?",
                (operation, team),
            ).fetchone()
            cap = db.execute(
                "SELECT min(cap) FROM limits WHERE operation=? AND scope IN ('',?)",
                (operation, key),
            ).fetchone()[0]
            active = db.execute(
                "SELECT expires FROM incidents WHERE scope=? AND state='active'", (key,)
            ).fetchone()
            reason, retry = "normal", 0
            if active:
                reason, retry = "adaptive_block", active["expires"] - now
            elif team_cap and team_requests > team_cap[0]:
                reason, retry = "tenant_limit", team_start + self.window - now
            elif cap is not None and requests > cap:
                reason, retry = "operation_limit", start + self.window - now
            return {
                "scope": key,
                "operation": operation,
                "start": start,
                "reason": reason,
                "retry": retry,
                "version": _version(db),
                "enforce": enforce,
            }

    def record(self, ticket, event, *, window, enforce):
        """Persist minimal outcome data. Never save event.actor, route or signals."""
        if type(enforce) is not bool or ticket["enforce"] is not enforce:
            raise ValueError("Expected the original enforcement flag")
        _bounded(window, 3600)
        with self._transaction() as (db, now):
            key, start = ticket["scope"], ticket["start"]
            event_id = db.execute(
                """INSERT INTO events VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    key,
                    ticket["operation"],
                    now,
                    start,
                    event.status,
                    event.requests,
                    event.failures,
                    event.reason,
                    event.action,
                    event.retry,
                    window,
                    ticket["version"],
                ),
            ).lastrowid
            if (
                event.action != "block"
                and 200 <= event.status < 300
                and now < start + self.window
            ):
                changed = db.execute(
                    "UPDATE counters SET successes=successes+1 WHERE scope=? AND start=?",
                    (key, start),
                ).rowcount
                if changed:
                    self._observe(db, now, ticket, event_id, enforce)
            return event_id

    def _observe(self, db, now, ticket, event_id, enforce):
        key = ticket["scope"]
        start = ticket["start"]
        count = db.execute(
            "SELECT successes FROM counters WHERE scope=? AND start=?", (key, start)
        ).fetchone()[0]
        auto = enforce and self.mode == "auto" and count >= self.threshold
        incident = db.execute(
            "SELECT * FROM incidents WHERE scope=? AND start=?", (key, start)
        ).fetchone()
        if incident:
            db.execute(
                "UPDATE incidents SET count=? WHERE id=?", (count, incident["id"])
            )
            # An earlier recommendation cannot suppress the configured threshold.
            # Preserve an operator's explicit rejection or rollback.
            if (
                auto
                and incident["state"] == "pending"
                and not db.execute(
                    "SELECT 1 FROM incidents WHERE scope=? AND state='active'", (key,)
                ).fetchone()
            ):
                version = _audit(
                    db,
                    now,
                    "auto",
                    incident["operation"],
                    key,
                    incident["id"],
                    changed=True,
                )
                db.execute(
                    """UPDATE incidents SET reason='volume', state='active',
                    created=?, expires=?, event_id=?, version=? WHERE id=?""",
                    (now, now + self.ttl, event_id, version, incident["id"]),
                )
            return
        if count < min(3, self.threshold):
            return
        samples, avg = db.execute(
            """SELECT count(*),avg(successes) FROM
            (SELECT successes FROM counters WHERE scope=? AND start<?
             ORDER BY start DESC LIMIT 10)""",
            (key, start),
        ).fetchone()
        if count >= self.threshold:
            reason = "volume"
        elif samples >= 3 and count >= 3 and count > 3 * avg:
            reason = "baseline"
        else:
            return
        self._propose(
            db,
            now,
            ticket,
            event_id,
            count,
            avg,
            reason,
            auto=auto,
        )

    def _propose(self, db, now, row, event_id, count, baseline, reason, *, auto=False):
        operation, key = row["operation"], row["scope"]
        existing = db.execute(
            "SELECT * FROM incidents WHERE scope=? AND (start=? OR state='active')",
            (key, row["start"]),
        ).fetchone()
        if existing:
            return dict(existing)
        state = (
            "observed" if self.mode == "observe" else ("active" if auto else "pending")
        )
        # A delayed review must not outlive its retained source event.
        expires = (
            now + self.ttl
            if auto
            else row.get("timestamp", now) + min(self.retention, 3600)
        )
        number = db.execute(
            "INSERT INTO incidents VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                operation,
                row["start"],
                reason,
                state,
                count,
                baseline,
                event_id,
                now,
                expires,
                _version(db) + int(auto),
            ),
        ).lastrowid
        _audit(db, now, "auto" if auto else state, operation, key, number, changed=auto)
        return _incident(db, number)

    def recommend(self, event_id, findings):
        """Bind a review to a local event. A model can never activate a hold."""
        if type(findings) not in (tuple, list) or not all(
            isinstance(f, Finding) for f in findings
        ):
            raise TypeError("Expected a list or tuple of Finding records")
        if not any(f.layer != "0" and f.label == "suspicious" for f in findings):
            return None
        with self._transaction() as (db, now):
            event = _one(
                db, "SELECT * FROM events WHERE id=?", (_bounded(event_id, 2**63 - 1),)
            )
            if event["action"] == "block" or now - event["timestamp"] >= min(
                self.retention, 3600
            ):
                return None
            count = db.execute(
                "SELECT count(*) FROM events WHERE scope=? AND start=? AND status BETWEEN 200 AND 299",
                (event["scope"], event["start"]),
            ).fetchone()[0]
            return self._propose(db, now, event, event_id, count, None, "review")

    def preview(self, incident_id):
        """Counterfactual count on retained traffic, not a forecast of future harm."""
        with self._transaction() as (db, _):
            row = _incident(db, incident_id)
            counts = _one(
                db,
                """SELECT count(*) AS events,
                count(CASE WHEN action!='block' THEN 1 END) AS would_block,
                count(CASE WHEN status BETWEEN 200 AND 299 THEN 1 END) AS successful
                FROM events WHERE scope=?""",
                (row["scope"],),
            )
            return dict(row, **counts, ttl=self.ttl, current_version=_version(db))

    def _transition(self, db, now, row, state):
        key, number = row["scope"], row["id"]
        changed = "active" in (row["state"], state)
        version = _audit(db, now, state, row["operation"], key, number, changed=changed)
        db.execute(
            "UPDATE incidents SET state=?, version=?, expires=? WHERE id=?",
            (
                state,
                version,
                now + self.ttl if state == "active" else min(row["expires"], now),
                number,
            ),
        )

    def _decide(self, incident_id, state, expected_version):
        with self._transaction() as (db, now):
            row = _incident(db, incident_id)
            if expected_version is not None and (
                type(expected_version) is not int or _version(db) != expected_version
            ):
                raise ValueError("Policy changed. Preview again")
            if row["state"] != ("active" if state == "rolled_back" else "pending"):
                raise ValueError("Incident is not eligible for this action")
            if (
                state == "active"
                and db.execute(
                    "SELECT 1 FROM incidents WHERE scope=? AND state='active'",
                    (row["scope"],),
                ).fetchone()
            ):
                raise ValueError("Scope already has an active restriction")
            self._transition(db, now, row, state)
            return _incident(db, incident_id)

    def approve(self, incident_id, *, expected_version=None):
        return self._decide(incident_id, "active", expected_version)

    def reject(self, incident_id, *, expected_version=None):
        return self._decide(incident_id, "rejected", expected_version)

    def rollback(self, incident_id, *, expected_version=None):
        return self._decide(incident_id, "rolled_back", expected_version)

    def set_limit(
        self, operation, limit, *, tenant=None, actor=None, expected_version=None
    ):
        """Apply a cap in addition to existing guard policy. None removes this cap."""
        operation = _name(operation)
        if limit is not None:
            _bounded(limit, 100000)
        if tenant is None and actor is None:
            scope = ""
        elif actor is None:
            scope = _tenant_hash(self._secret, tenant, operation)
        else:
            scope = _scope_hash(self._secret, tenant, actor, operation)
        with self._transaction() as (db, now):
            if expected_version is not None and (
                type(expected_version) is not int or _version(db) != expected_version
            ):
                raise ValueError("Policy changed. Reload before editing")
            args = operation, scope
            old = db.execute(
                "SELECT cap FROM limits WHERE operation=? AND scope=?", args
            ).fetchone()
            previous = old[0] if old else None
            version = _audit(
                db,
                now,
                "limit",
                operation,
                scope,
                changed=previous != limit,
                previous_cap=previous,
                cap=limit,
            )
            if limit is None:
                db.execute("DELETE FROM limits WHERE operation=? AND scope=?", args)
            else:
                db.execute(
                    "INSERT OR REPLACE INTO limits VALUES(?,?,?,?)",
                    (*args, limit, version),
                )
            return {
                "operation": operation,
                "scope": scope,
                "cap": limit,
                "version": version,
            }

    def _list(self, table, limit):
        with self._transaction() as (db, _):
            return [
                dict(row)
                for row in db.execute(
                    f"SELECT * FROM {table} ORDER BY id DESC LIMIT ?",
                    (_bounded(limit),),
                )
            ]

    def events(self, limit=100):
        return self._list("events", limit)

    def history(self, limit=100):
        return self._list("history", limit)

    def incidents(self, limit=100):
        return self._list("incidents", limit)

    def rules(self):
        with self._transaction() as (db, _):
            return [
                dict(row)
                for row in db.execute("SELECT * FROM limits ORDER BY operation,scope")
            ]

    def status(self):
        with self._transaction() as (db, _):
            return dict(
                self._settings,
                version=_version(db),
                **_one(
                    db,
                    """
                SELECT count(*) AS incidents,
                count(CASE WHEN state='active' THEN 1 END) AS active,
                count(CASE WHEN state='pending' THEN 1 END) AS pending,
                (SELECT count(*) FROM events) AS events FROM incidents""",
                ),
            )
