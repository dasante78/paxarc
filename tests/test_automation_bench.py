import asyncio
import json
from pathlib import Path

from paxarc.automation_bench import CASES, MODEL, PROMPT, run

SNAPSHOT = Path(__file__).parents[1] / "benchmarks" / "automation-local.json"


class Replay:
    def __init__(self, rows):
        self.labels = iter(row[key] for row in rows for key in ("llm_core", "llm"))
        self.inputs = []

    def analyze(self, signals, prompt):
        assert prompt == PROMPT
        self.inputs.append(signals)
        return next(self.labels)


def test_recorded_comparison():
    archive = json.loads(SNAPSHOT.read_text())
    reviewer = Replay(archive["cases"])
    result = asyncio.run(run(reviewer))
    assert archive.pop("model") == MODEL
    assert len(archive.pop("pair_ms")) == len(result.pop("pair_ms")) == len(CASES) == 12
    assert result == archive
    assert len(reviewer.inputs) == 24
    for basic, rich in zip(reviewer.inputs[::2], reviewer.inputs[1::2], strict=True):
        assert set(basic) == {"window", "sensitive", "requests", "failures", "status"}
        assert set(rich) == set(basic) | {"records", "scheduled", "new_workflow"}
        assert all(rich[k] == v for k, v in basic.items())
    # Deliberately impossible to infer purpose from these fields alone.
    assert reviewer.inputs[17] == reviewer.inputs[19]
    assert reviewer.inputs[21] == reviewer.inputs[23]
    assert sum(c.review for c in CASES) == 6
    assert [r["status"] for r in result["cases"]] == [
        200,
        403,
        200,
        200,
        429,
        429,
        429,
        429,
        200,
        200,
        200,
        200,
    ]
    assert result["scores"]["all_checks"] == {
        "flagged": 5,
        "missed": 1,
        "false_flags": 3,
    }


def test_no_model_and_outage_leave_responses_unchanged():
    class Offline:
        def analyze(self, signals, prompt):
            raise TimeoutError

    reference = asyncio.run(run())
    outage = asyncio.run(run(Offline()))
    assert reference["scores"]["rules_ml"] == outage["scores"]["all_checks"]
    assert reference["pair_ms"] == []
    for row in outage["cases"]:
        assert row.pop("llm") == row.pop("llm_core") == "unavailable"
    assert reference["cases"] == outage["cases"]
    assert reference["cases"][1]["reason"] == "ownership"
    assert reference["cases"][3]["ml"] == "suspicious"
    assert not reference["cases"][3]["blocked"]
