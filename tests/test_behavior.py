"""Behavioral reference history and risk signals on fictional, clocked activity."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from paxarc import Behavior, Guard, Live, Policy


class Capture:
    def __init__(self):
        self.samples = []
        self.label = "normal"

    def analyze(self, data, prompt):
        self.samples.append(data)
        return self.label


def configured(now, *, model=None, **settings):
    tracker = Behavior(learning=3, history=8, clock=lambda: now[0], **settings)
    check = Live(
        model,
        behavior=tracker,
        volume=lambda s: s["size"],
        learn=lambda s: s["train"],
        action="block",
        shadow=False,
        calls=200,
        concurrency=16,
    )
    return Guard(
        Policy(mode="protect", limit=1000), live=check, scope=lambda s: s["target"]
    )


def request(
    guard,
    *,
    actor="person",
    tenant="team",
    operation="reports",
    status=200,
    size=10,
    train=True,
):
    params = {
        "path": "/private",
        "size": size,
        "train": train,
        "target": {"actor": actor, "tenant": tenant, "operation": operation},
    }
    decision = guard.begin(params)
    blocked = decision[-2] != "normal"
    guard.record(*decision, blocked, 403 if blocked else status, scope=params)
    return guard.live.decisions[-1]


def test_scoped_counts_correlate_operations_and_accounts():
    now = [100]
    model = Capture()
    guard = configured(now, model=model)
    request(guard)
    request(guard, operation="login")
    request(guard, actor="other")
    request(guard)
    request(guard, tenant="unrelated")
    assert [
        (row["samples"], row["actor_rate"], row["operation_rate"], row["tenant_rate"])
        for row in model.samples
    ] == [(0, 1, 1, 1), (0, 2, 1, 2), (0, 1, 2, 3), (1, 3, 3, 4), (0, 1, 1, 1)]
    assert all(row["learning"] for row in model.samples)
    assert "person" not in str(model.samples) and "/private" not in str(model.samples)
    now[0] += 60
    request(guard)
    assert model.samples[-1]["actor_rate"] == model.samples[-1]["tenant_rate"] == 1
    assert model.samples[-1]["samples"] == 2


def test_risk_and_explanation_historical_alert_age():
    now = [0]
    guard = configured(now)
    for _ in range(3):
        assert request(guard).risk == 0
    assert request(guard, size=31).evidence == ("unusual_volume",)
    assert guard.events[-1].status == 403
    decision = request(guard, size=31)
    assert decision.risk == 45 and decision.label == "suspicious"
    assert request(guard, actor="other", size=31).risk == 0
    now[0] += 60
    assert request(guard, size=30).risk == 0
    assert guard.events[-1].status == 200
    now[0] += 3600 * 25
    decision = request(guard)
    assert decision.risk == 35 and decision.label == "normal"
    assert set(decision.evidence) == {"unusual_hour", "unusual_day"}
    # A novel time that did not pass the block threshold still cannot train the baseline.
    assert request(guard).risk == 35
    request(guard, operation="new")
    transition = request(guard)
    assert transition.risk == 60 and "unusual_sequence" in transition.evidence
    assert guard.events[-1].status == 403
    assert "reports" not in str(guard.live.decisions)


def test_cross_endpoint_rate_and_alert_risk_saturate():
    now = [0]
    guard = configured(now)
    for _ in range(3):
        request(guard)
        now[0] += 61
    for _ in range(3):
        request(guard, operation="other")
    high = request(guard, size=40)
    assert set(high.evidence) == {"unusual_rate", "unusual_sequence", "unusual_volume"}
    assert high.risk == 95
    for _ in range(8):
        assert request(guard, size=40).risk == 100


def test_unapproved_or_failed_activity_cannot_train():
    model = Capture()
    guard = configured([0], model=model)
    request(guard, status=404)
    request(guard, train=False)
    for label in "uncertain", "suspicious", "invalid":
        model.label = label
        request(guard)
    model.label = "normal"
    request(guard)
    assert (
        model.samples[-1]["samples"] == 0 and model.samples[-1]["historical_risk"] == 1
    )
    request(guard)
    request(guard)
    request(guard, size=500)
    assert not model.samples[-1]["learning"] and model.samples[-1]["risk"] == 45
    request(guard)
    assert model.samples[-1]["samples"] == 3


def test_bounded_cardinality_and_history():
    model = Capture()
    guard = configured([0], model=model, capacity=2)
    for _ in range(15):
        request(guard)
    assert model.samples[-1]["samples"] == 8
    assert model.samples[-1]["actor_rate"] == 9
    request(guard, tenant="two")
    request(guard, tenant="three")
    request(guard)
    assert model.samples[-1]["samples"] == 0


def test_concurrent_workers_share_bounded_history():
    guard = configured([100], model=Capture())
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: request(guard, actor=str(n % 4)), range(80)))
    assert len(guard.live.decisions) == 80
    assert guard.live.used == 80 and all(
        d.failure is None for d in guard.live.decisions
    )


def test_behavior_uses_mapped_path_without_logging_it():
    model = Capture()
    check = Live(model, behavior=Behavior())
    guard = Guard(live={"/one": check, "/two": check})
    for path in ("/one", "/two", "/one"):
        params = {"path": path}
        guard.record(*guard.begin(params), False, 200, scope=params)
    assert [f["samples"] for f in model.samples] == [0, 0, 1]
    assert all(event.route == "*" for event in guard.events)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"actor": ""},
        {"tenant": None},
        {"operation": "x" * 257},
        {"size": True},
        {"size": -1},
        {"size": 10**9 + 1},
        {"train": "yes"},
    ],
)
def test_invalid_behavior_input_never_learns(kwargs):
    model = Capture()
    guard = configured([0], model=model)
    assert request(guard, **kwargs).failure == "context"
    assert not model.samples
    request(guard)
    assert model.samples[-1]["samples"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"learning": False},
        {"history": 10},
        {"history": 4097},
        {"capacity": -1},
        {"threshold": 0},
        {"threshold": 101},
        {"clock": 1},
    ],
)
def test_invalid_behavior_configuration(kwargs):
    with pytest.raises((ValueError, TypeError)):
        Behavior(**kwargs)
