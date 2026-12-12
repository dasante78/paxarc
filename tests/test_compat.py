import asyncio
import json
from dataclasses import asdict

import pytest

from compat import export
from paxarc import runtime_bench as bench


def test_checked_in_cases_match_asgi():
    assert export.main(["--check"]) == 0


def test_check_rejects_missing_or_stale_cases(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "cases.json"
    monkeypatch.setattr(export, "FIXTURE", fixture)
    assert export.main(["--check"]) == 1
    assert not fixture.exists()
    assert export.main([]) == 0
    data = json.loads(fixture.read_text())
    data["cases"][0]["steps"][0]["expect"]["status"] = 500
    stale = json.dumps(data, indent=2) + "\n"
    fixture.write_text(stale)
    assert export.main(["--check"]) == 1
    assert "python -m compat.export" in capsys.readouterr().err
    assert fixture.read_text() == stale


def test_expansion_matches_paxbench():
    data = json.loads(export.FIXTURE.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["policy"] == {
        "limit": 120,
        "failures": 5,
        "window": 60,
        "sensitive": ["/billing"],
    }
    traces = asyncio.run(bench.replay())
    assert len(data["cases"]) == len(traces) == 27
    for case, trace in zip(data["cases"], traces, strict=True):
        assert trace["passed"]
        assert (case["name"], case["mode"]) == (trace["name"], trace["mode"])
        requests, final_reason = bench.scenarios[case["name"]]
        expanded = []
        for step in case["steps"]:
            assert step["repeat"] >= 1
            for i in range(step["repeat"]):
                expected = step["expect"].copy()
                for count in ("requests", "failures"):
                    expected[count] += i * step["increment"][count]
                expanded.append((step["request"], expected))
        assert len(expanded) == len(requests) == trace["steps"]
        for index, (request, observed) in enumerate(expanded):
            req = requests[index]
            assert request == asdict(req)
            if index == len(requests) - 1:
                assert observed == {key: trace[key] for key in observed}
                assert observed["reason"] == final_reason
            else:
                failed = req == bench.failed
                reason = "auth_failure" if failed else "normal"
                assert observed == bench.expected(req, case["mode"], reason) | {
                    "requests": index + 1,
                    "failures": index + 1 if failed else 0,
                }


def test_compression_rejects_lost_count_changes():
    results = [{"requests": n, "failures": 0} for n in (1, 2, 1)]
    with pytest.raises(ValueError, match="variable responses"):
        export.encode_run(bench.normal, results)
