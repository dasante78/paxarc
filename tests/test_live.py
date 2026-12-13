"""Synthetic pre-response decisions, with no external service or credentials."""

import asyncio
import json
import threading
from dataclasses import asdict

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from flask import Flask

from paxarc import (
    Behavior,
    ChatModel,
    Defense,
    Event,
    Guard,
    Live,
    LiveDecision,
    Pipeline,
    Policy,
    Signal,
    SignalSchema,
    protect,
    wrap_asgi,
)
from paxarc.providers import Budgeted, ScoredModel
from paxarc.settings import Settings, guard_options


class Reviewer:
    def __init__(self, label, remote=False):
        self.label = label
        self.remote_required = remote
        self.inputs = []

    def analyze(self, signals, prompt):
        self.inputs.append(signals)
        if isinstance(self.label, BaseException):
            raise self.label
        return self.label


TARGET = {"tenant": "private-team", "actor": "private-user", "operation": "export"}


def step(guard, *, path="/report", status=200, **values):
    request = {"path": path, "target": TARGET, **values}
    decision = guard.begin(request)
    reason, retry = decision[-2:]
    block = guard.policy.mode == "protect" and reason != "normal"
    guard.record(
        *decision, block, (429 if retry else 403) if block else status, scope=request
    )
    return guard.events[-1]


@pytest.mark.parametrize(
    "mode,action,shadow,status,reason,event_action",
    [
        ("protect", "throttle", True, 200, "live_shadow", "flag"),
        ("protect", "block", True, 200, "live_shadow", "flag"),
        ("monitor", "block", False, 200, "live_block", "would_block"),
        ("alert", "block", False, 200, "live_block", "would_block"),
        ("protect", "allow", False, 200, "normal", "allow"),
        ("protect", "flag", False, 200, "live_flag", "flag"),
        ("protect", "throttle", False, 429, "live_throttle", "block"),
        ("protect", "block", False, 403, "live_block", "block"),
    ],
)
def test_exact_path_enforcement_before_handler(
    mode, action, shadow, status, reason, event_action
):
    visits = []
    app = FastAPI()
    reviewer = Reviewer("suspicious")
    check = Live(reviewer, action=action, shadow=shadow, retry=7)
    routes = {"/report": check}
    guard = protect(app, Policy(mode=mode, sensitive=("/report",)), live=routes)
    routes.clear()

    @app.get("/report")
    def report():
        visits.append("report")
        return {"ok": True}

    with TestClient(app) as client:
        response = client.get(
            "/report?private=never", headers={"Authorization": "never"}
        )
        assert response.status_code == status
        assert response.headers.get("retry-after") == ("7" if status == 429 else None)
        assert len(visits) == int(status == 200)
        assert (guard.events[-1].reason, guard.events[-1].action) == (
            reason,
            event_action,
        )
        assert client.get("/another").status_code == 404
    assert reviewer.inputs == [
        {"requests": 1, "failures": 0, "window": 60, "sensitive": True}
    ]
    assert isinstance(check.decisions[-1], LiveDecision)
    assert check.decisions[-1].action == action
    assert check.decisions[-1].shadow is shadow
    assert "never" not in str(guard.events) + str(check.decisions)


def test_rules_and_denials_take_priority(tmp_path):
    reviewer = Reviewer("normal")
    live = Live(reviewer, shadow=False, fallback="allow")
    guard = Guard(
        Policy(mode="protect", limit=2),
        denied=lambda s: s.get("deny", False),
        live=live,
    )
    assert step(guard, deny=True).reason == "ownership"
    assert step(guard).status == 200
    assert step(guard).reason == "rate_limit"
    assert live.used == 1
    state = Defense(tmp_path / "state" / "db", threshold=1, mode="auto")
    shared = Guard(mode="protect", live=live, defense=state, scope=lambda s: TARGET)
    assert step(shared).status == 200
    assert step(shared).reason == "adaptive_block"
    assert live.used == 2


def test_local_and_remote_projection_escalation_and_budget(tmp_path):
    local = Reviewer("uncertain")
    remote = Reviewer("suspicious", remote=True)
    schema = SignalSchema(
        (
            Signal("private_context", "str"),
            Signal("count", "int", ("remote",)),
            Signal("audit", "bool", ("log",)),
        )
    )
    check = Live(
        local,
        escalate=remote,
        action="block",
        shadow=False,
        local_only=False,
        budget=8,
        cost_per_call=4,
        behavior=Behavior(),
        volume=lambda s: 300,
        schema=schema,
        values=lambda s: {"private_context": "only local", "count": 3, "audit": True},
    )
    state = Defense(tmp_path / "state" / "db")
    guard = Guard(mode="protect", live=check, scope=lambda s: TARGET, defense=state)
    event = step(guard)
    assert event.status == 403
    assert check.decisions[-1].labels == ("uncertain", "suspicious")
    assert local.inputs[0]["private_context"] == "only local"
    assert local.inputs[0]["learning"] and local.inputs[0]["volume"] == 300
    assert "count" not in local.inputs[0] and "audit" not in local.inputs[0]
    assert remote.inputs == [
        {"requests": 1, "failures": 0, "window": 60, "sensitive": False, "count": 3}
    ]
    assert state.events()[0]["reason"] == "live_block"
    assert step(guard).reason == "live_unavailable"
    assert check.decisions[-1].failure == "budget"
    assert check.used == 2
    record = json.dumps([state.events(), asdict(event), asdict(check.decisions[0])])
    assert all(
        s not in record
        for s in ("only local", "private-team", "private-user", "/report")
    )


@pytest.mark.parametrize(
    "label,failure",
    [
        ("not-a-label", "invalid"),
        (None, "invalid"),
        ({"action": "block"}, "invalid"),
        (TimeoutError(), "timeout"),
        (ValueError("private-message"), "provider"),
        (asyncio.CancelledError(), "provider"),
        ("uncertain", None),
    ],
)
def test_unavailable_and_abstention(label, failure, caplog):
    for shadow in True, False:
        check = Live(Reviewer(label), shadow=shadow, fallback="throttle", retry=12)
        guard = Guard(mode="protect", live=check)
        event = step(guard)
        assert event.reason == ("live_unavailable" if shadow else "live_throttle")
        assert event.status == (200 if shadow else 429)
        assert event.retry == (0 if shadow else 12)
        assert check.decisions[-1].failure == failure
        assert "private-message" not in caplog.text + str(check.decisions)


def test_no_automatic_network_permissions():
    for remote in (
        Reviewer("normal", remote=True),
        ChatModel("https://model.invalid", "example"),
        Budgeted(Reviewer("normal", remote=True), calls=1),
    ):
        with pytest.raises(ValueError, match="local_only"):
            Live(remote)
        with pytest.raises(ValueError, match="local_only"):
            Live(Reviewer("uncertain"), escalate=remote)
    local = Reviewer("normal")
    check = Live(local)
    local.remote_required = True
    assert step(Guard(live=check)).reason == "live_unavailable"
    assert not local.inputs
    with pytest.raises(ValueError, match="local_only"):
        Guard(ai="gemini")
    assert isinstance(Guard(ai="ollama", model="qwen2.5:1.5b").live, Live)


def test_hosted_explicit_behavior_projection():
    remote = Reviewer("normal", remote=True)
    check = Live(remote, behavior=Behavior(), share_behavior=True, local_only=False)
    step(Guard(live=check, scope=lambda s: TARGET))
    assert remote.inputs[0]["risk"] == 0
    assert "private" not in str(remote.inputs)


def test_context_error_uses_fallback_without_provider(caplog):
    reviewer = Reviewer("normal")
    check = Live(
        reviewer,
        schema=SignalSchema(),
        values=lambda s: {"unknown": "private-message"},
        shadow=False,
        fallback="block",
    )
    assert step(Guard(mode="protect", live=check)).status == 403
    assert check.decisions[-1].failure == "context"
    assert not reviewer.inputs
    assert "private-message" not in caplog.text


def test_no_waiting_queue_after_timeout():
    started = threading.Event()
    unblock = threading.Event()

    class Slow:
        def analyze(self, data, prompt):
            started.set()
            unblock.wait(3)
            return "suspicious"

    check = Live(Slow(), timeout=0.05, concurrency=1, shadow=False, action="block")
    guard = Guard(mode="protect", live=check)
    try:
        assert step(guard).status == 200
        assert started.is_set() and check.decisions[-1].failure == "timeout"
        assert step(guard).status == 200
        assert check.decisions[-1].failure == "busy"
        assert check.used == 1
    finally:
        unblock.set()
        check.close()
    assert [d.label for d in check.decisions] == ["unavailable", "unavailable"]


def test_asgi_remains_responsive_while_model_runs():
    async def scenario():
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = threading.Event()

        class Slow:
            def analyze(self, fields, prompt):
                loop.call_soon_threadsafe(entered.set)
                return "normal" if release.wait(2) else "suspicious"

        app = FastAPI()

        @app.get("/{name}")
        def read(name):
            return {"name": name}

        check = Live(Slow(), timeout=1, shadow=False, action="block")
        wrapped = wrap_asgi(app, mode="protect", live={"/report": check})
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=wrapped), base_url="http://example.test"
        ) as client:
            first = asyncio.create_task(client.get("/report"))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                assert (await client.get("/health")).status_code == 200
                assert not first.done()
            finally:
                release.set()
            assert (await first).status_code == 200
        assert check.decisions[0].label == "normal"

    asyncio.run(scenario())


def test_shortcuts_and_automatic_flask_integration(monkeypatch, tmp_path):
    directory = tmp_path / "demo"
    monkeypatch.setenv("PAXARC_HOME", str(directory))
    Defense(directory / "defense.sqlite", threshold=15)
    guard = Guard(
        mode="protect", ai="behavior", adaptive="approve", scope=lambda s: TARGET
    )
    assert guard.defense.threshold == 15
    assert guard.live.shadow
    assert step(guard).status == 200
    with pytest.raises(ValueError, match="differs"):
        Guard(adaptive="auto", scope=lambda s: TARGET)
    with pytest.raises(ValueError, match="trusted"):
        Guard(adaptive="approve")
    with pytest.raises(TypeError, match="wrap_asgi"):
        protect(object())
    app = Flask(__name__)
    check = Live(ScoredModel(lambda data: 0.99), action="block", shadow=False)
    protect(app, mode="protect", live=check)
    assert app.test_client().get("/").status_code == 403
    assert check.decisions[-1].label == "suspicious"


def test_inline_settings_use_one_shared_budget(tmp_path):
    root = tmp_path / "demo"
    Defense(root / "defense.sqlite")
    Settings(inline="shadow", calls=1).save(root)
    with pytest.raises(ValueError, match="sensitive"):
        guard_options(lambda s: TARGET, directory=root)
    guard = Guard(
        **guard_options(lambda s: TARGET, directory=root, sensitive=("/a", "/b"))
    )
    assert step(guard, path="/a").reason == "normal"
    assert step(guard, path="/b").reason == "live_unavailable"
    assert step(guard, path="/c").reason == "normal"


@pytest.mark.parametrize(
    "args",
    [
        {"shadow": 1},
        {"local_only": "true"},
        {"fallback": "execute"},
        {"retry": False},
        {"calls": -1},
        {"concurrency": 0},
        {"cost_per_call": 1},
        {"budget": 1},
        {"timeout": float("nan")},
        {"share_behavior": 1},
        {"volume": lambda s: 0},
        {"learn": lambda s: False},
        {"schema": SignalSchema()},
    ],
)
def test_live_validation(args):
    with pytest.raises((ValueError, TypeError)):
        Live(Reviewer("normal"), **args)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "invalid"},
        {"mode": "protect", "policy": Policy()},
        {"ai": "statistics", "live": {}},
        {"live": {"relative": Live(Reviewer("normal"))}},
        {"live": True},
        {"live": {}},
        {"model": "demo"},
    ],
)
def test_guard_validation(kwargs):
    with pytest.raises((TypeError, ValueError)):
        Guard(**kwargs)


def test_live_events_in_review_pipeline():
    for reason, label in (
        ("live_unavailable", "unavailable"),
        ("live_block", "suspicious"),
        ("live_flag", "suspicious"),
        ("live_shadow", "suspicious"),
        ("live_throttle", "suspicious"),
    ):
        event = Event(0, "", "*", 200, 1, 0, reason, "flag")
        findings = asyncio.run(Pipeline(()).run(event))
        assert findings[0].label == label and findings[0].evidence == (reason,)


def test_convenience_parameters(tmp_path):
    root = tmp_path / "private"
    args = {
        "mode": "protect",
        "scope": lambda s: TARGET,
        "adaptive": "approve",
        "directory": root,
    }
    opts = {"threshold": 5, "ttl": 150, "window": 30}
    g = Guard(
        **args,
        ai="behavior",
        adaptive_options=opts,
        live_options={
            "behavior": Behavior(learning=3),
            "action": "block",
            "shadow": False,
            "volume": lambda s: s["size"],
        },
    )
    assert g.defense.ttl == 150 and g.defense.threshold == 5
    for _ in range(3):
        assert step(g, size=1).status == 200
    assert step(g, size=10).status == 403
    later = Guard(
        **args,
        ai="ollama",
        model="local",
        max_tokens=31,
        live_options={"timeout": 0.3, "calls": 0},
        adaptive_options={"window": 30},
    )
    assert step(later).reason == "live_unavailable" and later.live.timeout == 0.3
    assert later.defense.ttl == 150
    with pytest.raises(ValueError, match="configuration differs"):
        Guard(**args, adaptive_options={"threshold": 6})
    with pytest.raises(ValueError):
        Guard(**args, adaptive_options={"mode": "auto"})
    with pytest.raises(ValueError):
        Guard(ai="gemini", live_options={"local_only": False})
