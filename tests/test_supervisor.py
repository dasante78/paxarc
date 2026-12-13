"""Operator-approved changes and minimized, durable reviews on synthetic fixtures."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from paxarc import Defense, Event
from paxarc.settings import Settings, guard_options
from paxarc.supervisor import Supervisor, _claim, analyses


@pytest.fixture
def world(tmp_path):
    now = [100]
    file = tmp_path / "defense.sqlite"

    def open_store():
        return Defense(file, threshold=20, clock=lambda: now[0])

    d = open_store()

    def step(
        actor="hidden-name",
        operation="hidden-export",
        status=200,
        reason="normal",
        store=d,
    ):
        ticket = store.before(
            {"operation": operation, "tenant": "hidden-tenant", "actor": actor},
            enforce=True,
        )
        blocked = ticket["reason"] != "normal"
        outcome = Event(
            now[0],
            "secret",
            "/hidden",
            429 if blocked else status,
            1,
            0,
            ticket["reason"] if blocked else reason,
            "block" if blocked else "allow",
            ticket["retry"],
        )
        store.record(ticket, outcome, window=60, enforce=True)
        return outcome

    return SimpleNamespace(file=file, d=d, open=open_store, now=now, step=step)


def test_partial_hold(world):
    w = world
    for _ in range(3):
        w.step(reason="live_flag")
    worker = Supervisor(w.d, Settings(), propose=True)
    assert worker.poll()["suspicious"] == 1
    row = analyses(w.d)[0]
    assert row["cap"] == 1
    assert w.d.preview(1, cap=1)["successful"] == 2
    w.d.approve(1, expected_version=0, cap=1)
    assert w.step(store=w.open()).status == 429
    assert w.step("other").status == w.step(operation="other").status == 200
    assert w.d.preview(1)["cap"] == 1
    assert w.d.preview(1)["outcomes"]["stopped"] == 1
    w.now[0] += 61
    assert w.step().status == 200
    assert w.step().status == 429
    w.now[0] += 60
    assert w.step().status == 200
    assert w.d.history()[0]["action"] == "expired"
    assert w.d.history()[0]["cap"] == 1


def test_roll_back_limit_with_versions(world):
    d = world.d
    d.set_limit("hidden-export", 2)
    d.set_limit("hidden-export", 1)
    with pytest.raises(ValueError):
        d.undo_limit(1, expected_version=2)
    with pytest.raises(ValueError):
        d.undo_limit(2, expected_version=1)
    assert d.undo_limit(2, expected_version=2)["restored"] == 2
    assert d.rules()[0]["cap"] == 2
    assert world.step().status == world.step().status == 200
    assert world.step().status == 429


def test_worker_restart_timeout_and_recovery(world):
    w = world
    w.step()
    assert _claim(w.d, "statistics") is not None
    assert Supervisor(w.open(), Settings()).poll()["reviewed"] == 0
    w.now[0] += 121
    assert Supervisor(w.open(), Settings()).poll()["reviewed"] == 1
    assert analyses(w.d)[0]["attempts"] == 2
    assert Supervisor(w.open(), Settings()).poll()["reviewed"] == 0
    w.step()
    assert Supervisor(w.open(), Settings()).poll()["reviewed"] == 1


def test_concurrent_supervisors(world):
    for _ in range(5):
        world.step()
    workers = [Supervisor(world.open(), Settings()) for _ in range(6)]
    with ThreadPoolExecutor(6) as pool:
        counts = list(pool.map(lambda worker: worker.poll()["reviewed"], workers))
    assert sum(counts) == 1
    assert analyses(world.d)[0]["evidence"]["successes"] == 5


@pytest.mark.parametrize(
    "bad",
    [
        {"label": "override"},
        {"recommendation": "allow"},
        {"cap": True},
        {"cap": 2},
        {"extra": "ignore"},
        {"explanation": "<tag>"},
        {"label": "normal"},
    ],
)
def test_model_cannot_control_scope_or_decision(world, bad):
    world.step()
    world.step()
    worker = Supervisor(
        world.d, Settings(provider="ollama", model="fictional"), propose=True
    )
    result = {
        "label": "suspicious",
        "severity": "high",
        "explanation": "Two successful responses. Check for scheduled work.",
        "recommendation": "limit",
        "cap": 1,
    }
    worker.model = SimpleNamespace(generate=lambda *_: result | bad)
    assert worker.poll()["unavailable"] == 1
    assert not world.d.incidents()
    assert not world.d.rules()
    assert world.step().status == 200


def test_generated_suggestion_and_privacy(world):
    for _ in range(3):
        world.step()
    received = []

    def generate(facts, prompt, schema):
        received.append(json.dumps(facts))
        return {
            "label": "suspicious",
            "severity": "medium",
            "explanation": "Three successes with no baseline. Verify the scheduled job.",
            "recommendation": "limit",
            "cap": 2,
        }

    worker = Supervisor(
        world.d,
        Settings(provider="ollama", model="demo", calls=2, budget=1, cost_per_call=1),
        propose=True,
    )
    worker.model = SimpleNamespace(generate=generate)
    assert worker.poll()["remaining"] == 0
    assert (
        len(received) == 1
        and "hidden" not in received[0]
        and "secret" not in received[0]
    )
    r = analyses(world.d)[0]
    assert (r["cap"], r["incident_id"]) == (2, 1)
    assert world.step().status == 200
    assert world.d.preview(1)["cap"] == 2
    assert world.d.preview(1, pause=True)["cap"] is None
    with pytest.raises(ValueError, match="suggested"):
        world.d.approve(1, expected_version=0)
    world.d.approve(1, expected_version=0, cap=2)
    assert world.step().status == 429
    world.d.rollback(1, expected_version=1)
    assert world.step().status == 200
    assert world.d.preview(1)["outcomes"]["stopped"] == 1
    assert not worker.poll()["reviewed"]
    world.now[0] += 86401
    assert not analyses(world.d)


def test_migrate_previous_schema(world):
    world.step()
    world.d.set_limit("export", 4)
    with sqlite3.connect(world.file) as db:
        db.executescript(
            "DROP TABLE analyses; DROP TABLE storage; DROP TABLE temporary_caps; DROP INDEX event_group; PRAGMA user_version=0;"
        )
    d = world.open()
    assert len(d.events()) == 1 and d.rules()[0]["cap"] == 4
    assert d.storage(16)["max_mb"] == 16
    assert d.storage()["schema"] == 1
    with pytest.raises(ValueError):
        d.storage(0)
    with sqlite3.connect(world.file) as db:
        db.execute("PRAGMA user_version=99")
    with pytest.raises(ValueError, match="Upgrade"):
        world.open()


def test_shared_inline(tmp_path):
    root = tmp_path / "private"
    Defense(root / "defense.sqlite")
    Settings(inline="shadow", latency_ms=80).save(root)
    with pytest.raises(ValueError, match="paths"):
        guard_options(lambda _: None, directory=root)
    opts = guard_options(lambda _: None, directory=root, sensitive=("/reports",))
    assert opts["live"]["/reports"].shadow


def test_timeout_reserves_slot_without_consuming_next_job(world):
    from threading import Event as Barrier

    done = Barrier()
    barrier = Barrier()

    def classify(*_):
        barrier.wait(2)
        done.set()
        return "normal"

    world.step()
    worker = Supervisor(
        world.d, Settings(provider="ollama", model="demo", timeout=0.03)
    )
    worker.model = SimpleNamespace(analyze=classify)
    try:
        assert worker.poll()["unavailable"] == 1
        world.step("other")
        assert worker.poll() == {
            "reviewed": 0,
            "unavailable": 0,
            "suspicious": 0,
            "remaining": 9,
        }
    finally:
        barrier.set()
    assert done.wait(1)


def test_no_silent_pending_after_final_crash(world):
    world.step()
    for _ in range(3):
        assert _claim(world.d, "statistics")
        world.now[0] += 121
    assert not _claim(world.d, "statistics")
    assert analyses(world.d)[0]["label"] == "unavailable"


def test_partial_deployment_does_not_relax_a_stricter_rule(world):
    d = world.d
    world.step(reason="live_shadow")
    world.step(reason="live_shadow")
    Supervisor(d, Settings(), propose=True).poll()
    d.set_limit("hidden-export", 1)
    with pytest.raises(ValueError):
        d.approve(1, expected_version=0, cap=5)
    d.approve(1, expected_version=1, cap=5)
    assert world.step().status == 429


def test_operator_commands(world, monkeypatch, capsys):
    import sys

    from paxarc.cli import main

    monkeypatch.setenv("PAXARC_HOME", str(world.file.parent))
    for item in ("PAXARC_MODE", "PAXARC_MODEL", "PAXARC_PROVIDER"):
        monkeypatch.delenv(item, raising=False)
    Settings().save(world.file.parent)
    # Re-open with the real system clock for this CLI test.
    d = Defense(world.file, create=False)
    for _ in range(3):
        world.step(store=d, reason="live_shadow")

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["paxarc", *args])
        main()
        return json.loads(capsys.readouterr().out)

    assert cli("doctor", "--connect")["synthetic"]
    assert cli("storage", "--max-mb", "24")["max_mb"] == 24
    assert not cli("suggest")[0]["applied"]
    assert cli("supervise", "--once", "--propose")["reviewed"] == 1
    assert cli("analyses")[0]["recommendation"] == "limit"
    assert cli("preview", "1")["cap"] == 1
    assert cli("preview", "1", "--pause")["cap"] is None
    assert cli("approve", "1", "--version", "0", "--cap", "2")["state"] == "active"
    assert cli("rollback", "1", "--version", "1")["state"] == "rolled_back"
    cli("set-limit", "export", "5", "--version", "2")
    index = cli("history")[0]["id"]
    assert cli("undo-limit", str(index), "--version", "3")["restored"] is None
