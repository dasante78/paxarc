import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paxarc import (
    Event,
    Guard,
    Pipeline,
    Policy,
    ReviewInbox,
    Signal,
    SignalSchema,
    Stage,
    protect,
)


class Capture:
    def __init__(self):
        self.calls = []

    def analyze(self, signals, prompt):
        self.calls.append(signals)
        return "normal"


def test_end_to_end():
    local, remote = Capture(), Capture()
    queue = ReviewInbox()
    pipeline = Pipeline(
        (
            Stage("1", "stats", local),
            Stage("1.5", "opinion", remote, destination="remote"),
        )
    )
    fields = SignalSchema(
        (
            Signal("tier", "int"),
            Signal("batch", "bool", ("remote",)),
            Signal("zone", "str", ("log",)),
        )
    )
    values = {"tier": 2, "batch": False, "zone": "west"}
    sink = []
    app = FastAPI()
    guard = protect(
        app,
        Policy(mode="protect", window=45, sensitive=("/billing",)),
        principal=lambda s: "private",
        denied=lambda s: s["path"] == "/billing",
        inbox=queue,
        signal_provider=lambda s: values,
        signal_schema=fields,
        sink=sink.append,
    )
    with TestClient(app) as client:
        assert client.get("/ordinary").status_code == 404
        assert client.get("/billing?search=private").status_code == 403
    values["tier"] = 9
    assert not local.calls and not remote.calls and queue.pending == 1
    assert sink[-1].signals == guard.events[-1].signals == {"zone": "west"}
    (findings,) = asyncio.run(queue.drain(pipeline))
    assert [f.label for f in findings] == ["suspicious", "normal", "normal"]
    core = dict(requests=1, failures=0, status=403, window=45, sensitive=True)
    assert local.calls == [core | {"tier": 2}]
    assert remote.calls == [core | {"batch": False}]
    assert queue.pending == queue.dropped == 0
    assert guard.events[-1].action == "block"


def test_malformed_signals_do_not_leak_or_change_enforcement(caplog):
    queue = ReviewInbox(1)
    app = FastAPI()
    guard = protect(
        app,
        Policy(mode="protect"),
        denied=lambda s: True,
        inbox=queue,
        signal_schema=SignalSchema(),
        signal_provider=lambda s: {"extra": "private"},
    )
    with TestClient(app) as client:
        for _ in range(2):
            assert client.get("/").status_code == 403
    guard.reset()
    assert queue.pending == queue.dropped == 1
    assert not guard.events[0].signals
    assert "private" not in caplog.text
    assert "discarded" in caplog.text


def test_queue_bounds_and_fifo():
    q = ReviewInbox(2, flagged_only=False)

    def event(reason):
        return Event(1, "actor", "*", 200, 1, 0, reason, "allow")

    assert not q.submit(event("reset"))
    assert q.submit(event("normal"))
    assert q.submit(event("ownership"))
    assert not q.submit(event("rate_limit"))
    assert q.pending == 2 and q.dropped == 1
    assert asyncio.run(q.drain(Pipeline(()), limit=1))[0][0].label == "normal"
    assert asyncio.run(q.drain(Pipeline(())))[0][0].evidence == ("ownership",)
    assert asyncio.run(q.drain(Pipeline(()))) == ()


@pytest.mark.parametrize("bad", [True, 0, -1, 10001, 1.2])
def test_limits(bad):
    with pytest.raises(ValueError):
        ReviewInbox(bad)
    with pytest.raises(ValueError):
        asyncio.run(ReviewInbox().drain(Pipeline(()), limit=bad))


def test_settings():
    with pytest.raises(ValueError):
        Signal("path", "str")
    with pytest.raises(ValueError):
        Guard(signal_schema=SignalSchema())
    with pytest.raises(ValueError):
        Guard(signal_provider=lambda s: {})


def test_versioned_event_legacy_and_unknown():
    from dataclasses import asdict

    event = Event(1, "actor", "*", 200, 1, 0, "normal", "allow")
    record = asdict(event)
    assert record.pop("schema_version") == "1.0"
    assert record.pop("signals") == {}
    assert Event(**record) == event
    with pytest.raises(ValueError):
        Event(**record, schema_version="next")


def test_sink_does_not_mutate_history_and_events_remain_hashable():
    event = Event(1, "actor", "*", 200, 1, 0, "normal", "allow", signals={"tier": 2})
    guard = Guard(sink=lambda value: value.signals.clear())
    guard.emit(event)
    assert guard.events[-1].signals == {"tier": 2}
    assert event in {guard.events[-1]}
