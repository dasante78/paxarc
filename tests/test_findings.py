import json
from dataclasses import FrozenInstanceError

import pytest

from paxarc.findings import Finding, summarize


@pytest.mark.parametrize("layer", ["0", "1", "1.5", "2", "3", "4"])
def test_round_trip(layer):
    finding = Finding(layer, "guard.v1", "suspicious", ("rate_limit",), 0.8, "review")
    record = json.loads(json.dumps(finding.to_dict()))
    assert record["schema_version"] == "1.0"
    copy = Finding.from_dict(record)
    record["evidence"].clear()
    assert copy == finding
    with pytest.raises(FrozenInstanceError):
        copy.label = "normal"


def test_minimal_record():
    assert Finding.from_dict(
        {"schema_version": "1.0", "layer": "1", "source": "local", "label": "skipped"}
    ) == Finding("1", "local", "skipped")


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": "2.0"},
        {"action": "block"},
        {"layer": 1},
        {"layer": "5"},
        {"source": ""},
        {"source": "x" * 65},
        {"source": "a\nb"},
        {"label": "allow"},
        {"recommendation": "block"},
        {"evidence": "abc"},
        {"evidence": ["a"] * 17},
        {"evidence": ["run()"]},
        {"evidence": [{}]},
        {"score": True},
        {"score": "1"},
        {"score": float("nan")},
        {"score": float("inf")},
        {"score": -0.1},
        {"score": 1.01},
    ],
)
def test_invalid_record(change):
    record = Finding("0", "guard", "normal").to_dict()
    with pytest.raises(ValueError):
        Finding.from_dict(record | change)


def test_required_version_and_immutable_input():
    with pytest.raises(ValueError):
        Finding.from_dict({"layer": "0", "source": "guard", "label": "normal"})
    with pytest.raises(ValueError):
        Finding("0", "guard", "normal", evidence=[])


def test_summary_is_conservative_and_order_independent():
    normal = Finding("0", "guard", "normal", score=1)
    alert = Finding("2", "local", "suspicious", score=0, recommendation="notify")
    assert summarize([]) == "unavailable"
    assert summarize([normal]) == "normal"
    for label in ("uncertain", "unavailable", "skipped"):
        missing = Finding("1", "model", label)
        assert summarize([normal, missing]) == "uncertain"
        assert summarize([alert, normal, missing]) == "suspicious"
        assert summarize([missing, normal, alert]) == "suspicious"
