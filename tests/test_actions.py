"""Application-controlled checks with synthetic account and resource identifiers."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from paxarc import Action, ActionGate, Budget

READ = Action("team-red", "worker-one", "read", "documents")
SHARE = Action(
    "team-red", "worker-one", "send", "tools", "doc:v2", "inbox-1", "assistant-1"
)
MODEL = Action("team-red", "worker-one", "complete", "ai")
CONFIG = {
    "documents": Budget(
        60,
        actor={"records": 6, "bytes": 100, "unique": 2},
        tenant={"records": 9, "unique": 3},
    ),
    "tools": Budget(20, actor={"requests": 1}, approval=True),
    "ai": Budget(60, actor={"tokens": 20}, tenant={"cost": 12}),
}


@pytest.fixture
def store(tmp_path):
    now = [10]
    path = tmp_path / "private" / "actions.db"
    return now, path, ActionGate(path, CONFIG, clock=lambda: now[0])


def test_data_across_routes_and_workers(store):
    now, path, gate = store
    export = replace(READ, operation="export", delegate="other")

    def send(action, *ids, size=20):
        return gate.reserve(
            action,
            authorized=True,
            resources=ids,
            usage={"records": len(ids), "bytes": size},
        )

    assert send(READ, "a", "a", "b").allowed
    now[0] += 25
    gate = ActionGate(path, CONFIG, clock=lambda: now[0])
    assert send(export, "b", "b", "b", "b").reason == "actor_records"
    assert send(export, "b", size=81).reason == "actor_bytes"
    assert send(export, "c").reason == "actor_unique"
    assert send(export, "a", "b", "b", size=80).allowed
    assert gate.usage(READ) == {
        "actor": {"records": 6, "bytes": 100, "unique": 2},
        "tenant": {"records": 6, "unique": 2},
    }
    coworker = replace(READ, actor="worker-two")
    assert send(coworker, "c", "d").reason == "tenant_unique"
    assert send(coworker, "c", "a", "a").allowed
    assert send(coworker, "c").reason == "tenant_records"
    assert send(replace(READ, tenant="team-blue"), "d").allowed
    now[0] = 70
    assert gate.usage(export)["actor"] == {"records": 3, "bytes": 80, "unique": 2}
    assert send(READ, "c").reason == "actor_unique"
    now[0] = 95
    assert send(READ, "c").allowed


def test_single_use_exact_consent(store):
    now, _path, gate = store
    ticket = gate.approve(SHARE)

    def attempt(action):
        return gate.reserve(action, authorized=True, ticket=ticket)

    for field in [
        "actor",
        "tenant",
        "delegate",
        "resource",
        "destination",
        "operation",
    ]:
        assert attempt(replace(SHARE, **{field: "changed"})).reason == "approval"
    assert gate.reserve(SHARE, authorized=False, ticket=ticket).reason == "unauthorized"
    assert gate.reserve(SHARE, authorized=True).status == 403
    assert attempt(SHARE).allowed
    assert attempt(SHARE).reason == "approval"
    ticket = gate.approve(SHARE, ttl=21)
    assert attempt(SHARE).reason == "actor_requests"
    now[0] += 20
    assert attempt(SHARE).allowed  # quota rejection did not consume consent
    ticket = gate.approve(SHARE, ttl=2)
    now[0] += 2
    assert attempt(SHARE).reason == "approval"
    assert gate.usage(SHARE)["actor"]["requests"] == 1


def test_batch_approval_covers_ids_and_usage(tmp_path):
    gate = ActionGate(
        tmp_path / "gate",
        {"tools": Budget(60, tenant={"unique": 3, "bytes": 100}, approval=True)},
    )
    ticket = gate.approve(SHARE, usage={"bytes": 30}, resources=["a", "b"])

    def execute(size, ids):
        return gate.reserve(
            SHARE, authorized=True, ticket=ticket, usage={"bytes": size}, resources=ids
        )

    assert execute(31, ["a", "b"]).status == 403
    assert execute(30, ["a", "c"]).status == 403
    assert execute(30, ["b", "a"]).allowed


def test_reconcile_and_expire(store):
    now, _path, gate = store

    def book(tokens, cost, actor=MODEL):
        return gate.reserve(
            actor, authorized=True, usage={"tokens": tokens, "cost": cost}
        )

    charge = book(20, 12)
    assert charge.allowed and charge.receipt not in repr(charge)
    assert book(1, 1).reason == "actor_tokens"
    assert book(1, 1, replace(MODEL, actor="another")).reason == "tenant_cost"
    for invalid in [
        {"tokens": 20},
        {"cost": 13, "tokens": 1},
        {"tokens": 0, "cost": -1},
    ]:
        with pytest.raises(ValueError):
            gate.settle(charge.receipt, usage=invalid)
    assert gate.usage(MODEL) == {"actor": {"tokens": 20}, "tenant": {"cost": 12}}
    assert gate.settle(charge.receipt, usage={"tokens": 5, "cost": 4})
    assert not gate.settle(charge.receipt, usage={"tokens": 0, "cost": 0})
    pending = book(15, 8)
    assert pending.allowed
    assert book(1, 1).status == 429
    now[0] += 60
    assert not gate.settle(pending.receipt, usage={"tokens": 0, "cost": 0})
    assert book(20, 12).allowed


@pytest.mark.parametrize("approval", [False, True])
def test_races(tmp_path, approval):
    config = {
        "tools": Budget(
            30, tenant={"requests": 99 if approval else 3}, approval=approval
        )
    }
    gates = [ActionGate(tmp_path / "shared", config) for _ in range(8)]
    ticket = gates[0].approve(SHARE) if approval else None

    def run(i):
        action = SHARE if approval else replace(SHARE, actor=str(i))
        return gates[i % 8].reserve(action, authorized=True, ticket=ticket).allowed

    with ThreadPoolExecutor(8) as pool:
        allowed = list(pool.map(run, range(24)))
    assert sum(allowed) == (1 if approval else 3)


@pytest.mark.parametrize("invalid", [None, True, 0, -1, 1.5, 2**53, "4"])
def test_invalid_usage(store, invalid):
    _, _, gate = store
    with pytest.raises(ValueError):
        gate.reserve(MODEL, authorized=True, usage={"tokens": invalid, "cost": 1})
    assert gate.usage(MODEL)["tenant"]["cost"] == 0


def test_required_context(store):
    _, _, gate = store
    with pytest.raises(ValueError):
        gate.reserve(SHARE, authorized=1)
    with pytest.raises(ValueError):
        gate.reserve(READ, authorized=True, usage={"bytes": 1, "records": 1})
    with pytest.raises(ValueError):
        gate.reserve(MODEL, authorized=True, usage={"cost": 1})
    with pytest.raises(ValueError):
        gate.approve(MODEL, usage={"cost": 1, "tokens": 1})
    for bad in [
        replace(SHARE, group="other"),
        replace(SHARE, actor="bad\nname"),
        replace(SHARE, delegate=""),
        replace(SHARE, resource=""),
    ]:
        with pytest.raises(ValueError):
            gate.approve(bad)


def test_private_storage_and_time(store):
    now, path, gate = store
    ticket = gate.approve(SHARE)
    result = gate.reserve(SHARE, authorized=True, ticket=ticket)
    for secret in (
        ticket,
        result.receipt,
        SHARE.actor,
        SHARE.resource,
        SHARE.delegate,
        SHARE.destination,
        SHARE.tenant,
    ):
        assert secret.encode() not in path.read_bytes()
    with pytest.raises(ValueError):
        ActionGate(path, {"tools": Budget(1, actor={"requests": 3})})
    now[0] -= 1
    with pytest.raises(ValueError):
        gate.usage(SHARE)
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        ActionGate(path, CONFIG)


def test_refuse_other_databases_and_missing_file(tmp_path, store):
    _, path, gate = store
    other = tmp_path / "unrelated"
    other.touch(mode=0o600)
    db = sqlite3.connect(other)
    db.execute("CREATE TABLE existing (a)")
    db.close()
    with pytest.raises(ValueError):
        ActionGate(other, CONFIG)
    path.rename(tmp_path / "moved")
    with pytest.raises(sqlite3.OperationalError):
        gate.reserve(MODEL, authorized=True, usage={"cost": 1, "tokens": 1})
    assert not path.exists()
