import asyncio
from dataclasses import replace
from threading import Barrier
from threading import Event as Gate

import pytest

from paxarc.engine import Event
from paxarc.findings import Finding
from paxarc.pipeline import Pipeline, Stage
from paxarc.review import ChatModel
from paxarc.signals import Signal, SignalSchema

EVENT = Event(
    12, "actor-id", "/account", 200, 50, 1, "normal", "allow", signals={"logged": 2}
)


class Reviewer:
    def __init__(self, label="normal"):
        self.label = label
        self.calls = []

    def analyze(self, signals, prompt):
        self.calls.append((signals.copy(), prompt))
        signals.clear()
        if isinstance(self.label, BaseException):
            raise self.label
        return self.label


@pytest.mark.parametrize(
    "reason", ["auth_failure", "auth_limit", "rate_limit", "ownership"]
)
def test_guard_survives_conflicting_review(reason):
    event = replace(EVENT, reason=reason, action="would_block")
    pipeline = Pipeline((Stage("1", "check", Reviewer(), when="flagged"),))
    assert asyncio.run(pipeline.run(event)) == (
        Finding("0", "guard", "suspicious", (reason,)),
        Finding("1", "check", "normal"),
    )
    assert event.action == "would_block"


def test_empty_pipeline_and_reset():
    assert asyncio.run(Pipeline(()).run(EVENT)) == (
        Finding("0", "guard", "normal", ("normal",)),
    )
    model = Reviewer()
    pipeline = Pipeline((Stage("4", "offline", model),))
    findings = asyncio.run(pipeline.run(replace(EVENT, reason="reset")))
    assert [f.label for f in findings] == ["skipped", "skipped"]
    assert not model.calls


@pytest.mark.parametrize("strategy", ["parallel", "cascade"])
def test_permissions_and_isolation(strategy):
    local, remote = Reviewer(), Reviewer()
    schema = SignalSchema(
        (
            Signal("logged", "int", ("log",)),
            Signal("trusted", "bool"),
            Signal("tier", "str", ("remote",)),
            Signal("risk", "float", ("remote", "local")),
        )
    )
    values = {"logged": 7, "tier": "pro", "trusted": False, "risk": 0.7}
    pipeline = Pipeline(
        (
            Stage("1.5", "local", local),
            Stage("2", "remote", remote, "remote", prompt="Review usage"),
        ),
        strategy=strategy,
    )
    asyncio.run(pipeline.run(EVENT, values=values, schema=schema, window=45))
    base = {
        "requests": 50,
        "failures": 1,
        "status": 200,
        "sensitive": True,
        "window": 45,
        "risk": 0.7,
    }
    assert local.calls == [(base | {"trusted": False}, "Review this event")]
    assert remote.calls == [(base | {"tier": "pro"}, "Review usage")]
    assert values["risk"] == 0.7
    assert EVENT.signals == {"logged": 2}


def test_invalid_inputs_never_call_reviewer():
    model = Reviewer()
    pipeline = Pipeline((Stage("1", "check", model),))
    schema = SignalSchema((Signal("tier", "str", ("remote",)),))
    for kwargs in (
        {"values": {"tier": "pro"}},
        {"schema": schema, "values": {"tier": False}},
        {"window": True},
        {"window": 3601},
    ):
        with pytest.raises(ValueError):
            asyncio.run(pipeline.run(EVENT, **kwargs))
    with pytest.raises(ValueError):
        asyncio.run(pipeline.run(replace(EVENT, requests="private")))
    assert not model.calls


def test_network_review_requires_explicit_remote_even_for_loopback():
    class NetworkReviewer(Reviewer):
        remote_required = True

    for model in (
        ChatModel("https://example.invalid/chat", "example"),
        ChatModel("http://localhost:11434/api/chat", "example", ollama=True),
        NetworkReviewer(),
    ):
        with pytest.raises(ValueError, match="remote"):
            Stage("2", "test", model)
        Stage("2", "test", model, destination="remote")


def test_cascade_skips_do_not_consume_budget_or_replace_last_label():
    skipped = Reviewer()
    pipeline = Pipeline(
        (
            Stage("1", "first", Reviewer("uncertain")),
            Stage("1.5", "skip", skipped, when="flagged"),
            Stage("2", "fast", Reviewer("suspicious"), when="uncertain"),
            Stage("3", "deep", Reviewer("normal"), when="flagged"),
            Stage("4", "last", skipped),
        ),
        max_calls=3,
    )
    findings = asyncio.run(pipeline.run(EVENT))
    assert [f.label for f in findings] == [
        "normal",
        "uncertain",
        "skipped",
        "suspicious",
        "normal",
        "skipped",
    ]
    assert findings[2].evidence == ("condition",)
    assert findings[-1].evidence == ("budget",)
    assert not skipped.calls


def test_parallel_independent_with_ordered_budget():
    both_running = Barrier(2)

    class Concurrent(Reviewer):
        def analyze(self, signals, prompt):
            both_running.wait(timeout=1)
            return self.label

    skipped = Reviewer()
    pipeline = Pipeline(
        (
            Stage("2", "first", Concurrent("uncertain")),
            Stage("3", "conditional", skipped, when="uncertain"),
            Stage("1", "second", Concurrent("suspicious")),
            Stage("4", "last", skipped),
        ),
        max_calls=2,
        strategy="parallel",
    )
    findings = asyncio.run(pipeline.run(EVENT))
    assert [f.label for f in findings] == [
        "normal",
        "uncertain",
        "skipped",
        "suspicious",
        "skipped",
    ]
    assert findings[-1].evidence == ("budget",)
    assert not skipped.calls


@pytest.mark.parametrize(
    "label",
    [
        "block",
        "skipped",
        ["normal"],
        None,
        RuntimeError("private"),
        asyncio.CancelledError(),
    ],
)
def test_failed_review_never_escalates_as_uncertain(label):
    skipped = Reviewer()
    pipeline = Pipeline(
        (
            Stage("1", "broken", Reviewer(label)),
            Stage("2", "skip", skipped, when="uncertain"),
            Stage("3", "other", Reviewer()),
        )
    )
    findings = asyncio.run(pipeline.run(EVENT))
    assert [f.label for f in findings] == ["normal", "unavailable", "skipped", "normal"]
    assert "private" not in repr(findings)
    assert not skipped.calls


def test_timeout_bounds_workers_across_runs_and_loop_shutdown():
    release = Gate()
    finished = Gate()

    class Waiting(Reviewer):
        def analyze(self, signals, prompt):
            release.wait(timeout=3)
            finished.set()
            return self.label

    pipeline = Pipeline((Stage("2", "slow", Waiting()),), timeout=0.1, max_calls=1)
    try:
        first = asyncio.run(pipeline.run(EVENT))[-1]
        assert first == Finding("2", "slow", "unavailable", ("timeout",))
        second = asyncio.run(pipeline.run(EVENT))[-1]
        assert second == Finding("2", "slow", "unavailable", ("capacity",))
    finally:
        release.set()
    assert finished.wait(timeout=1)


def test_zero_calls():
    model = Reviewer()
    pipeline = Pipeline((Stage("1", "disabled", model),), max_calls=0)
    assert asyncio.run(pipeline.run(EVENT))[-1].label == "skipped"
    assert not model.calls


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_calls": True},
        {"max_calls": -1},
        {"max_calls": 17},
        {"max_calls": 2.0},
        {"timeout": 0},
        {"timeout": True},
        {"timeout": 61},
        {"timeout": float("nan")},
        {"timeout": float("inf")},
        {"strategy": "other"},
    ],
)
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        Pipeline((), **kwargs)


def test_stage_configuration():
    model = Reviewer()
    with pytest.raises(TypeError):
        Stage("1", "review", None)
    for layer in ("0", "5", 1):
        with pytest.raises(ValueError):
            Stage(layer, "review", model)
    for kwargs in (
        {"destination": "log"},
        {"when": "invalid"},
        {"prompt": ""},
        {"prompt": "a" * 4097},
    ):
        with pytest.raises(ValueError):
            Stage("1", "review", model, **kwargs)
    with pytest.raises(ValueError):
        Pipeline((Stage("1", "review", model),) * 17)
