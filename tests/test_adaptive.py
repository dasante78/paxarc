"""Synthetic requests only. Explicit clocks and dedicated temporary databases."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paxarc import Defense, Finding, Guard, Pipeline, Policy, protect
from paxarc.adapters import install_flask

SCOPE = {
    "tenant": "company-private",
    "actor": "customer-private",
    "operation": "export",
}


def guard(defense, mode="protect", **options):
    return Guard(
        Policy(mode=mode),
        defense=defense,
        scope=lambda request: request["target"],
        **options,
    )


def step(g, target=SCOPE, status=200):
    request = {"path": "/not-recorded", "target": target}
    decision = g.begin(request)
    reason, retry = decision[-2:]
    block = g.policy.mode == "protect" and reason != "normal"
    g.record(
        *decision, block, (429 if retry else 403) if block else status, scope=request
    )
    return g.events[-1]


def test_scope_approval_rollback_and_audit(tmp_path):
    db = tmp_path / "private" / "defense.db"
    state = Defense(db, threshold=2)
    persisted = Defense(db, create=False)
    captured = []
    app1 = guard(state, on_defense_event=lambda i, e: captured.append((i, e)))
    app2 = guard(persisted)
    assert step(app1).status == step(app2).status == 200
    assert captured[0][0] == 1
    assert state.incidents() == persisted.incidents()
    row = persisted.incidents()[0]
    assert (row["state"], row["reason"], row["count"]) == ("pending", "volume", 2)
    assert step(app1).status == 200
    assert state.incidents()[0]["count"] == 3
    preview = state.preview(row["id"])
    assert preview["would_block"] == preview["successful"] == 3
    activated = state.approve(row["id"], expected_version=preview["current_version"])
    assert activated["state"] == "active"
    response = step(app2)
    assert response.reason == "adaptive_block" and response.status == 429
    assert step(app1).status == 429
    for field in SCOPE:
        assert step(app2, {**SCOPE, field: "other"}).status == 200
    assert step(app2, None).status == 200
    bypass = guard(state, denied=lambda s: True)
    assert step(bypass).status == 403
    control = guard(state, mode="monitor")
    assert step(control).action == "would_block"
    assert persisted.status()["active"] == 1
    assert state.rollback(row["id"])["state"] == "rolled_back"
    assert step(app1).status == 200
    with pytest.raises(ValueError):
        state.approve(row["id"])
    with pytest.raises(ValueError):
        state.rollback(row["id"])
    assert [r["action"] for r in state.history()] == [
        "rolled_back",
        "active",
        "pending",
    ]
    dumped = json.dumps([state.events(), state.history(), state.incidents()])
    for value in ("company-private", "customer-private", "/not-recorded"):
        assert value not in dumped
        assert value.encode() not in db.read_bytes()


def test_exact_ttl_retention_and_rejected_reuse(tmp_path):
    now = [100]
    d = Defense(
        tmp_path / "state",
        threshold=1,
        window=15,
        ttl=7,
        retention=20,
        clock=lambda: now[0],
    )
    g = guard(d)
    assert step(g).status == 200
    assert d.approve(1)["expires"] == 107
    now[0] = 106
    assert step(g).retry == 1
    now[0] = 107
    assert step(g).status == 200
    assert d.incidents()[0]["state"] == "expired"
    now[0] = 115
    step(g)
    assert d.reject(2)["state"] == "rejected"
    assert step(g).status == 200
    with pytest.raises(ValueError):
        d.approve(2)
    now[0] = 135
    assert not d.events() and not d.history() and not d.incidents()
    assert d.status()["version"] == 2
    assert step(g).status == 200
    assert d.incidents()[0]["id"] == 3
    now[0] += 20
    with pytest.raises(ValueError):
        d.approve(3)


@pytest.mark.parametrize("mode", ["monitor", "alert"])
def test_auto_never_activates_in_preview_or_alert(tmp_path, mode):
    d = Defense(tmp_path / "state", mode="auto", threshold=1)
    g = guard(d, mode)
    assert step(g).status == step(g).status == 200
    assert not d.status()["active"]


def test_observe_mode_is_advisory(tmp_path):
    d = Defense(tmp_path / "db", mode="observe", threshold=1)
    g = guard(d)
    assert step(g).status == 200
    assert d.incidents()[0]["state"] == "observed"
    with pytest.raises(ValueError):
        d.approve(1)
    assert step(g).status == 200


def test_active_restrictions_survive_restart_and_expire(tmp_path):
    now = [500]
    d = Defense(
        tmp_path / "db",
        mode="auto",
        threshold=2,
        window=10,
        ttl=3,
        clock=lambda: now[0],
    )
    g = guard(d)
    assert [step(g).status for _ in range(3)] == [200, 200, 429]
    g.reset()
    g = guard(Defense(tmp_path / "db", create=False, clock=lambda: now[0]))
    assert step(g).retry == 3
    now[0] += 3
    assert step(g).status == 200
    assert len(d.incidents()) == 1
    assert d.history()[0]["action"] == "expired"


def test_previously_routine_activity_surfaces_after_three_windows(tmp_path):
    now = [100]
    d = Defense(
        tmp_path / "state", window=10, mode="auto", threshold=30, clock=lambda: now[0]
    )
    g = guard(d)
    for _ in range(3):
        assert step(g).status == 200
        now[0] += 10
    assert not d.incidents()
    for _ in range(4):
        assert step(g).status == 200
    row = d.incidents()[0]
    assert (row["reason"], row["state"], row["baseline"]) == ("baseline", "pending", 1)
    assert step(g).status == 200
    assert d.status()["version"] == 0


def test_late_response_never_changes_new_window(tmp_path):
    now = [0]
    d = Defense(
        tmp_path / "db", mode="auto", threshold=2, window=5, clock=lambda: now[0]
    )
    g = guard(d)
    earlier = g.begin({"target": SCOPE, "path": "/"})
    now[0] = 5
    assert step(g).status == 200
    g.record(*earlier, False, 200)
    assert not d.incidents()
    assert step(g).status == 200
    assert step(g).status == 429


def test_scoped_caps_and_precedence(tmp_path):
    now = [1]
    d = Defense(tmp_path / "state", window=7, threshold=50, clock=lambda: now[0])
    g = guard(d)
    assert step(g).status == 200
    d.set_limit("export", 3)
    d.set_limit("export", 1, tenant=SCOPE["tenant"], actor=SCOPE["actor"])
    d.set_limit("export", 4, tenant=SCOPE["tenant"])
    assert len(d.rules()) == 3
    assert step(g).reason == "operation_limit"
    second = {**SCOPE, "actor": "second"}
    assert step(g, second).status == step(g, second).status == 200
    assert step(g, second).reason == "tenant_limit"
    assert step(g, {**SCOPE, "tenant": "other"}).status == 200
    assert step(g, {**SCOPE, "operation": "home"}).status == 200
    d.set_limit("export", None, tenant=SCOPE["tenant"])
    assert step(g, second).reason == "operation_limit"
    assert step(g, second).retry == 7
    assert step(guard(d, denied=lambda _: True)).reason == "ownership"
    now[0] += 7
    assert step(g).status == 200
    assert step(g).reason == "operation_limit"
    d.set_limit("export", None, tenant=SCOPE["tenant"], actor=SCOPE["actor"])
    assert step(g).status == 200
    assert step(g).reason == "operation_limit"
    assert d.history()[0]["previous_cap"] == 1
    assert (asyncio.run(Pipeline(()).run(g.events[-1])))[0].label == "suspicious"


def test_review_recommendation_requires_human_and_eligible_activity(tmp_path):
    d = Defense(tmp_path / "db", mode="auto", threshold=50)
    g = guard(d)
    assert step(g).status == 200
    for label in ("normal", "unavailable", "uncertain", "skipped"):
        assert d.recommend(1, [Finding("2", "example", label)]) is None
    assert d.recommend(1, [Finding("0", "guard", "suspicious")]) is None
    positive = (Finding("2", "example", "suspicious"),)
    row = d.recommend(1, positive)
    assert row["state"] == "pending" and row["reason"] == "review"
    assert step(g).status == 200
    assert d.recommend(2, positive)["id"] == row["id"]
    version = d.preview(1)["current_version"]
    d.set_limit("unrelated", 3)
    with pytest.raises(ValueError):
        d.approve(1, expected_version=version)
    d.approve(1, expected_version=d.preview(1)["current_version"])
    assert step(g).status == 429
    assert d.recommend(3, positive) is None
    with pytest.raises(TypeError):
        d.recommend(2, [{"state": "active"}])


def test_only_one_restriction_can_be_active(tmp_path):
    now = [5]
    d = Defense(tmp_path / "db", threshold=1, window=10, clock=lambda: now[0])
    g = guard(d)
    step(g)
    now[0] += 10
    step(g)
    d.approve(2)
    with pytest.raises(ValueError):
        d.approve(1)
    assert step(g).status == 429


def test_independent_connections_share_caps_under_concurrency(tmp_path):
    path = tmp_path / "db"
    d = Defense(path, threshold=50, clock=lambda: 1)
    d.set_limit("export", 6)
    guards = [guard(Defense(path, create=False, clock=lambda: 1)) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(lambda i: step(guards[i % 4]).status, range(20)))
    assert statuses.count(200) == 6
    assert d.status()["events"] == 20
    assert d.status()["incidents"] == 0


def test_process_boundary(tmp_path):
    path = tmp_path / "db"
    store = Defense(path, threshold=1)
    g = guard(store)
    step(g)
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys;from paxarc import Defense;Defense(sys.argv[1],create=False).approve(1)",
            str(path),
        ],
        check=True,
        timeout=15,
    )
    assert step(g).status == 429


def test_fastapi_and_flask_share_state(tmp_path):
    d = Defense(tmp_path / "state", threshold=1)
    api = FastAPI()

    @api.get("/export")
    def export():
        return {}

    protect(api, Policy(mode="protect"), defense=d, scope=lambda _: SCOPE)
    with TestClient(api) as client:
        assert client.get("/export").status_code == 200
    d.approve(1)
    from flask import Flask

    flask = Flask(__name__)
    install_flask(flask, Policy(mode="protect"), defense=d, scope=lambda _: SCOPE)
    response = flask.test_client().get("/export")
    assert response.status_code == 429
    assert 0 < int(response.headers["Retry-After"]) <= 120


def test_database_and_observer_outage_never_disables_local_rules(tmp_path, caplog):
    def failed_hook(*args):
        raise RuntimeError("sensitive hook text")

    d = Defense(tmp_path / "db")
    g = guard(d, on_defense_event=failed_hook)
    assert step(g).status == 200
    assert "sensitive hook text" not in caplog.text
    assert "event hook failed" in caplog.text
    (tmp_path / "db").unlink()
    assert step(g).status == 200
    assert step(guard(d, denied=lambda s: True)).status == 403
    assert not (tmp_path / "db").exists()


def test_db_validation(tmp_path):
    path = tmp_path / "db"
    with pytest.raises(FileNotFoundError):
        Defense(path, create=False)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE sample (data)")
    path.chmod(0o600)
    with pytest.raises(ValueError):
        Defense(path)
    fresh = tmp_path / "new"
    store = Defense(fresh)
    with pytest.raises(ValueError):
        Defense(fresh, mode="auto")
    if os.name == "posix":
        assert fresh.stat().st_mode & 0o077 == 0
        fresh.chmod(0o644)
        with pytest.raises(PermissionError):
            Defense(fresh)
    with pytest.raises(ValueError):
        Guard(defense=store)
    with pytest.raises(ValueError):
        Guard(scope=lambda x: None)


@pytest.mark.parametrize(
    "field,value",
    [("operation", "/user/query"), ("actor", ""), ("tenant", 0), ("actor", "a" * 257)],
)
def test_invalid_scope(tmp_path, field, value):
    with pytest.raises(ValueError):
        step(guard(Defense(tmp_path / "db")), {**SCOPE, field: value})


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "protect"},
        {"window": True},
        {"ttl": 0},
        {"ttl": 3601},
        {"retention": 5},
        {"threshold": -1},
        {"threshold": 1.5},
    ],
)
def test_invalid_options(tmp_path, kwargs):
    with pytest.raises(ValueError):
        Defense(tmp_path / "db", **kwargs)


@pytest.mark.parametrize("reject", [False, True])
def test_threshold_after_early_review(tmp_path, reject):
    d = Defense(tmp_path / "db", mode="auto", threshold=3)
    g = guard(d)
    assert step(g).status == 200
    proposed = d.recommend(1, [Finding("2", "example", "suspicious")])
    assert proposed["state"] == "pending"
    if reject:
        d.reject(proposed["id"])
    assert step(g).status == step(g).status == 200
    (incident,) = d.incidents()
    assert incident["count"] == 3
    assert incident["id"] == proposed["id"]
    if reject:
        assert incident["state"] == "rejected"
        assert step(g).status == 200
    else:
        assert incident["state"] == "active"
        assert incident["reason"] == "volume"
        assert incident["event_id"] == 3
        assert d.history()[0]["action"] == "auto"
        assert step(g).status == 429
        d.rollback(incident["id"])
        assert step(g).status == 200
        assert d.status()["active"] == 0


def test_corrupt_stored_configuration_rejected(tmp_path):
    path = tmp_path / "db"
    state = Defense(path)
    config = dict(state.status())
    with sqlite3.connect(path) as db:
        db.execute("UPDATE config SET settings=?", (json.dumps(config),))
    with pytest.raises(ValueError, match="stored defense settings"):
        Defense(path, create=False)


def test_expire_incidents_across_multiple_batches(tmp_path):
    now = [100]
    state = Defense(
        tmp_path / "db", mode="auto", threshold=1, ttl=4, clock=lambda: now[0]
    )
    g = guard(state)
    for actor in range(130):
        target = dict(SCOPE, actor=str(actor))
        if actor % 100 == 0:
            g.reset()
        assert step(g, target).status == 200
    assert state.status()["active"] == 130
    now[0] += 5
    assert state.status()["active"] == 0
    assert state.status()["version"] == 260


def test_late_recommendation_cannot_outlive_retained_evidence(tmp_path):
    now = [100]
    state = Defense(
        tmp_path / "db", ttl=5, window=10, retention=20, clock=lambda: now[0]
    )
    g = guard(state)
    step(g)
    now[0] = 119
    pending = state.recommend(1, [Finding("2", "example", "suspicious")])
    assert pending["expires"] == 120
    now[0] = 121
    with pytest.raises(ValueError):
        state.approve(pending["id"])
    assert not state.events()
    assert state.incidents()[0]["state"] == "expired"
    assert state.incidents()[0]["expires"] == 120
