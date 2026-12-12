import asyncio
import json
import sys
from pathlib import Path

import pytest

from paxarc.provider_bench import compare, main


class Replay:
    def __init__(self, labels):
        self.calls = []
        self.labels = iter(labels)

    def analyze(self, signals, prompt):
        self.calls.append(signals)
        return next(self.labels)


def test_archived_local_experiment():
    snapshot = json.loads(
        (Path(__file__).parents[1] / "benchmarks/qwen-local.json").read_text()
    )
    replay = Replay(snapshot["labels"])
    report = asyncio.run(
        compare(replay, name=snapshot["model"], repeats=3, call_limit=36)
    )
    for key, value in report.items():
        if key != "latency_ms":
            assert snapshot[key] == value
    assert len(replay.calls) == 36
    assert all(
        set(x) == {"requests", "failures", "window", "status", "sensitive"}
        for x in replay.calls
    )
    assert snapshot["labels"] == snapshot["labels"][:12] * 3


def test_failures_and_abstentions_are_counted():
    report = asyncio.run(compare(Replay(["uncertain"] * 6), name="offline"))
    assert report["rows"]["model"] == dict(
        detected=0, misses=6, false_flags=0, uncertain=6, unavailable=6
    )
    assert report["failure_reasons"] == {"review_failed": 6}
    assert report["rows"]["rules_model"]["detected"] == 3


@pytest.mark.parametrize("budget", [True, 0, 11, 61])
def test_budget_before_any_call(budget):
    model = Replay([])
    with pytest.raises(ValueError):
        asyncio.run(compare(model, name="test", call_limit=budget))
    assert not model.calls


@pytest.mark.parametrize("provider", ["jev", "gemini"])
def test_hosted_opt_in(monkeypatch, provider):
    monkeypatch.setattr(
        sys, "argv", ["bench", "--provider", provider, "--call-limit", "12"]
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
