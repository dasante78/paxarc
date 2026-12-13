"""Reserve capacity and consume delegated approvals before a sensitive side effect."""

import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import time

from .adaptive import _name
from .durable import _bounded, _prepare

_APP_ID = 1346454321
_MAX = 2**53 - 1  # Exact in both SDKs.
_AMOUNTS = ("records", "bytes", "tokens", "cost")
_METRICS = ("requests", *_AMOUNTS, "unique")
_TOKEN = re.compile(r"[0-9a-f]{64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


@dataclass(frozen=True)
class Action:
    """Trusted server context. Use the same actor across delegates and routes."""

    tenant: str
    actor: str
    operation: str
    group: str
    resource: str = ""
    destination: str = ""
    delegate: str = ""


@dataclass(frozen=True)
class Budget:
    """Positive integer caps over the preceding window in seconds."""

    window: int
    actor: dict[str, int] = field(default_factory=dict)
    tenant: dict[str, int] = field(default_factory=dict)
    approval: bool = False


@dataclass(frozen=True)
class Reservation:
    allowed: bool
    status: int
    reason: str
    receipt: str | None = field(default=None, repr=False)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _text(value, *, optional=False):
    if type(value) is not str or (
        not (optional and value == "")
        and (
            not value.strip(" ") or len(value.encode()) > 512 or _CONTROL.search(value)
        )
    ):
        raise ValueError("Expected a stable identifier of 1–512 UTF-8 bytes")


def _caps(values):
    if type(values) is not dict or values.keys() - set(_METRICS):
        raise ValueError("Invalid budget metrics")
    return {key: _bounded(n, _MAX) for key, n in values.items()}


def _settings(groups):
    if type(groups) is not dict or not groups:
        raise ValueError("Provide at least one group")
    budgets = {}
    config = []
    for name, budget in groups.items():
        _name(name)
        if type(budget) is not Budget or type(budget.approval) is not bool:
            raise ValueError("Expected a Budget with boolean approval")
        window = _bounded(budget.window, 2592000)
        actor, tenant = _caps(budget.actor), _caps(budget.tenant)
        if not (actor or tenant):
            raise ValueError("Configure at least one cap")
        budgets[name] = Budget(window, actor, tenant, budget.approval)
        config.append(
            [
                name,
                window,
                budget.approval,
                [actor.get(k) for k in _METRICS],
                [tenant.get(k) for k in _METRICS],
            ]
        )
    return budgets, _json(sorted(config))


def _amounts(usage, expected, minimum):
    if type(usage) is not dict or usage.keys() != expected:
        raise ValueError("Supply exactly the configured amounts")
    if any(type(v) is not int or not minimum <= v <= _MAX for v in usage.values()):
        raise ValueError("Invalid usage amount")
    return [usage.get(key) for key in _AMOUNTS]


def _file(path):
    file = Path(path).absolute()
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent = file.parent.lstat()
    if (
        os.name != "posix"
        or not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != os.geteuid()
        or parent.st_mode & 0o077
    ):
        raise PermissionError("Use an owner-only POSIX directory")
    uri = _prepare(path)
    info = file.lstat()
    if info.st_nlink != 1 or info.st_mode & 0o100:
        raise PermissionError("Use a private database file with mode 0600")
    return uri


class ActionGate:
    """Single-host SQLite ledger. Storage failures raise and must stop the action."""

    def __init__(self, path, groups: dict[str, Budget], *, clock=None):
        self._groups, self._settings = _settings(groups)
        self._uri = _file(path)
        self._clock = (lambda: int(time())) if clock is None else clock
        with self._transaction() as db:
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
            if not app_id and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                # executescript would commit the transaction before creating the tables.
                for statement in (
                    Path(__file__).with_name("actions.sql").read_text().splitlines()
                ):
                    db.execute(statement)
                db.execute(f"PRAGMA application_id={_APP_ID}")
                db.execute(
                    "INSERT INTO action_config VALUES(1,?,?,0)",
                    (secrets.token_bytes(32), self._settings),
                )
            elif app_id != _APP_ID:
                raise ValueError("Use a dedicated Paxarc action database")
            self._secret, settings = db.execute(
                "SELECT secret,settings FROM action_config WHERE id=1"
            ).fetchone()
            if settings != self._settings or len(self._secret) != 32:
                raise ValueError("Action store settings differ")

    @contextmanager
    def _transaction(self):
        with closing(
            sqlite3.connect(self._uri, uri=True, timeout=1, isolation_level=None)
        ) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA max_page_count=131072")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()

    @contextmanager
    def _write(self):
        with self._transaction() as db:
            now = self._clock()
            if type(now) is not int or not 0 <= now <= _MAX - 2592000:
                raise ValueError("Expected Unix time in seconds")
            updated = db.execute(
                """UPDATE action_config SET last_time=?
                   WHERE id=1 AND secret=? AND settings=? AND last_time<=?""",
                (now, self._secret, self._settings, now),
            )
            if updated.rowcount != 1:
                raise ValueError("Store changed or clock moved backwards")
            db.execute("DELETE FROM approvals WHERE expires<=?", (now,))
            db.execute("DELETE FROM charges WHERE expires<=?", (now,))
            yield db, now

    def _hash(self, *values):
        return hmac.digest(self._secret, _json(values).encode(), "sha256").hex()

    def _policy(self, action):
        if type(action) is not Action or _name(action.group) not in self._groups:
            raise ValueError("Unknown action group")
        budget = self._groups[action.group]
        _name(action.operation)
        _text(action.tenant)
        _text(action.actor)
        _text(action.resource, optional=not budget.approval)
        _text(action.delegate, optional=not budget.approval)
        _text(action.destination, optional=True)
        return budget

    def _inputs(self, action, usage, resources):
        budget = self._policy(action)
        keys = budget.actor.keys() | budget.tenant.keys()
        amounts = _amounts(
            {} if usage is None else usage, keys.intersection(_AMOUNTS), 1
        )
        if (
            type(resources) not in (tuple, list)
            or len(resources) > 1000
            or bool(resources) != ("unique" in keys)
        ):
            raise ValueError(
                "Supply 1–1000 resource IDs only for distinct resource limits"
            )
        distinct = set()
        for item in resources:
            _text(item)
            distinct.add(self._hash("resource", action.tenant, item))
        ids = sorted(distinct)
        binding = self._hash(
            "binding",
            action.group,
            action.tenant,
            action.actor,
            action.operation,
            action.resource,
            action.destination,
            action.delegate,
            amounts,
            ids,
        )
        return budget, amounts, ids, binding

    def approve(self, action: Action, *, usage=None, resources=(), ttl=60) -> str:
        """Call only after independent consent for the exact action and usage."""
        budget, _, _, binding = self._inputs(action, usage, resources)
        if not budget.approval:
            raise ValueError("Approval is disabled for this group")
        _bounded(ttl, 3600)
        ticket = secrets.token_hex(32)
        with self._write() as (db, now):
            db.execute(
                "INSERT INTO approvals VALUES(?,?,?)",
                (self._hash("ticket", ticket), binding, now + ttl),
            )
        return ticket

    def _scopes(self, action, budget):
        actor = self._hash("actor", action.group, action.tenant, action.actor)
        tenant = self._hash("tenant", action.group, action.tenant)
        return (("actor", actor, budget.actor), ("tenant", tenant, budget.tenant))

    @staticmethod
    def _totals(db, scope, key, caps, ids=()):
        # Sum only configured metrics. Uncapped tenant-wide sums can overflow.
        columns = {
            k: "count(*)" if k == "requests" else f"coalesce(sum({k}),0)"
            for k in _METRICS[:-1]
            if k in caps
        }
        totals = {}
        if columns:
            row = db.execute(
                f"SELECT {','.join(columns.values())} FROM charges WHERE {scope}=?",
                (key,),
            ).fetchone()
            totals.update(zip(columns, row))
        if "unique" in caps:
            # Keep at most one batch of IDs in Python, even for large histories.
            pending = set(ids)
            count = 0
            for (item,) in db.execute(
                f"""SELECT DISTINCT resource FROM charges JOIN resources USING(receipt)
                    WHERE {scope}=?""",
                (key,),
            ):
                pending.discard(item)
                count += 1
            totals["unique"] = count + len(pending)
        return totals

    def usage(self, action: Action) -> dict[str, dict[str, int]]:
        """Current charges, including unconfirmed reservations. Advisory snapshot only."""
        budget = self._policy(action)
        with self._write() as (db, _):
            return {
                scope: self._totals(db, scope, key, caps)
                for scope, key, caps in self._scopes(action, budget)
            }

    def reserve(
        self, action: Action, *, authorized: bool, usage=None, resources=(), ticket=None
    ) -> Reservation:
        """Charge the upper bound before work. An unknown outcome remains charged."""
        if type(authorized) is not bool:
            raise ValueError("An explicit authorization decision is required")
        if not authorized:
            return Reservation(False, 403, "unauthorized")
        budget, amounts, ids, binding = self._inputs(action, usage, resources)
        if ticket is not None and not budget.approval:
            raise ValueError("Unexpected approval ticket")
        additions = dict(zip(_AMOUNTS, amounts), requests=1, unique=0)
        with self._write() as (db, now):
            if budget.approval:
                if type(ticket) is not str or not _TOKEN.fullmatch(ticket):
                    return Reservation(False, 403, "approval")
                token = self._hash("ticket", ticket)
                if not db.execute(
                    "SELECT 1 FROM approvals WHERE ticket=? AND binding=?",
                    (token, binding),
                ).fetchone():
                    return Reservation(False, 403, "approval")
            scopes = self._scopes(action, budget)
            for scope, key, caps in scopes:
                totals = self._totals(db, scope, key, caps, ids)
                for metric, total in totals.items():
                    if total + additions[metric] > caps[metric]:
                        return Reservation(False, 429, f"{scope}_{metric}")
            actor, tenant = (key for _, key, _ in scopes)
            receipt = secrets.token_hex(32)
            digest = self._hash("receipt", receipt)
            db.execute(
                "INSERT INTO charges VALUES(?,?,?,?,?,?,?,?,0)",
                (digest, tenant, actor, now + budget.window, *amounts),
            )
            db.executemany(
                "INSERT INTO resources VALUES(?,?)", ((digest, item) for item in ids)
            )
            if budget.approval:
                db.execute("DELETE FROM approvals WHERE ticket=?", (token,))
        return Reservation(True, 200, "allowed", receipt)

    def settle(self, receipt: str, *, usage: dict[str, int]) -> bool:
        """Refund unused amounts once. Requests and distinct IDs always count."""
        if type(receipt) is not str or not _TOKEN.fullmatch(receipt):
            return False
        digest = self._hash("receipt", receipt)
        with self._write() as (db, _):
            row = db.execute(
                "SELECT records,bytes,tokens,cost FROM charges WHERE receipt=? AND settled=0",
                (digest,),
            ).fetchone()
            if row is None:
                return False
            keys = {k for k, n in zip(_AMOUNTS, row) if n is not None}
            actual = _amounts(usage, keys, 0)
            if any(n is not None and n > cap for n, cap in zip(actual, row)):
                raise ValueError("Actual usage exceeds reservation")
            db.execute(
                """UPDATE charges SET records=?,bytes=?,tokens=?,cost=?,settled=1
                          WHERE receipt=?""",
                (*actual, digest),
            )
        return True
