import json
import sys
from importlib.resources import files

import pytest

from paxarc.bench import compare, suite
from paxarc.cli import main


@pytest.fixture()
def report():
    return suite()


def reference():
    return json.loads(files("paxarc").joinpath("baseline.json").read_text())


def test_runtime_contract(report):
    assert report["regressions"] == []
    assert len(report["traces"]) == 27
    for trace in report["traces"]:
        assert trace["passed"]
        if trace["mode"] != "protect":
            assert trace["called"]
        if trace["name"] == "Over the request limit" and trace["mode"] == "protect":
            assert trace["status"] == 429 and trace["retry"] == 48
        if trace["name"] == "Window expires":
            assert trace["requests"] == 1 and trace["called"]
        assert "actor" not in trace


def test_regressions_are_not_hidden_by_aggregate(report):
    report["rows"][-1]["flagged"] -= 1
    report["profiles"][0]["false_flags"] += 1
    report["traces"][0]["passed"] = False
    report["corpus_sha256"] = "changed"
    errors = compare(report, reference())
    assert len(errors) == 4
    assert any("api/" in e for e in errors)
    assert any("ai-application" in e for e in errors)


def test_reference_change_requires_review(report):
    report["traces"].pop()
    report["profiles"].pop()
    assert len(compare(report, reference())) == 2


def test_check_fails_with_useful_report(report, monkeypatch, capsys):
    report["regressions"] = ["sample regression"]
    monkeypatch.setattr("paxarc.cli.suite", lambda timing: report)
    monkeypatch.setattr(sys, "argv", ["paxarc", "bench", "--check"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "sample regression" in captured.err
    assert json.loads(captured.out) == report


def test_timing_is_optional(report):
    assert "timing" not in report
    measured = suite(True)
    latency = measured.pop("timing")
    assert measured == report
    assert set(latency["results"]) == {"bare", "monitor", "protect"}
    for row in latency["results"].values():
        assert 0 <= row["p50"] <= row["p95"] <= row["p99"]
