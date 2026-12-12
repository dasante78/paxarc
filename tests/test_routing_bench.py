import json

from paxarc import routing_bench


def test_repeatable_routing_report():
    report = routing_bench.suite()
    assert json.loads(json.dumps(report)) == routing_bench.suite()
    assert (report["cases"], report["positives"], report["negatives"]) == (12, 6, 6)
    assert [
        (
            row["name"],
            row["flagged"],
            row["false_positives"],
            row["misses"],
            row["model_calls"],
            row["unavailable"],
        )
        for row in report["rows"]
    ] == [
        ("Rules", 4, 1, 3, 0, 0),
        ("Rules + statistics", 8, 3, 1, 0, 0),
        ("Rules + statistics + stub", 8, 3, 1, 8, 0),
    ]
    assert report["failure_check"] == {
        "passed": True,
        "model_calls": 1,
        "unavailable": 1,
        "action": "would_block",
    }


def test_failed_reviews_are_counted_and_probe_checks_failure(monkeypatch):
    # Swap the two outcomes. All regular calls fail and the outage unexpectedly
    # succeeds. The failure check must reject that outcome.
    def inverted(self, signals, prompt):
        self.calls += 1
        if self.offline:
            return "normal"
        raise ConnectionError("test")

    monkeypatch.setattr(routing_bench._Stub, "analyze", inverted)
    report = routing_bench.suite()
    row = report["rows"][-1]
    assert row["model_calls"] == row["unavailable"] == row["flagged"] == 8
    assert report["failure_check"]["passed"] is False
    assert report["failure_check"]["unavailable"] == 0
