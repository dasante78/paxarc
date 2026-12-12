"""Replay the same synthetic advisory contract as the Node SDK."""

import asyncio
import json
from pathlib import Path

import pytest

from paxarc import Event, Finding, Pipeline, SignalSchema, Stage, summarize

DATA = json.loads((Path(__file__).parents[1] / "compat/advisory.json").read_text())
SIGNALS = DATA["signals"]
FINDINGS = DATA["findings"]


def assert_json_equal(actual, expected):
    # Python considers False equal to 0. The JSON contract distinguishes them.
    assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def test_signal_contract():
    assert DATA["version"] == 1
    schema = SignalSchema.from_dict(SIGNALS["fields"])
    for destination, expected in SIGNALS["projections"].items():
        assert_json_equal(schema.project(SIGNALS["values"], destination), expected)
    for fields in SIGNALS["invalid_fields"]:
        with pytest.raises(ValueError):
            SignalSchema.from_dict(fields)
    for values in SIGNALS["invalid_values"]:
        for destination in SIGNALS["projections"]:
            with pytest.raises(ValueError):
                schema.project(values, destination)


def test_wire_findings():
    for row in FINDINGS["valid"]:
        assert_json_equal(Finding.from_dict(row).to_dict(), FINDINGS["defaults"] | row)
    for row in FINDINGS["invalid"]:
        with pytest.raises(ValueError):
            Finding.from_dict(row)


class Reviewer:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def analyze(self, signals, prompt):
        self.calls.append(signals.copy())
        signals.clear()
        if self.reply == "$error":
            raise RuntimeError("synthetic error")
        return self.reply


def make_stage(reply, **options):
    return Stage(model=Reviewer(reply), **options)


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda row: row["name"])
def test_advisory_pipeline(case):
    stages = tuple(make_stage(**row) for row in case["stages"])
    options = {k: case[k] for k in ("strategy", "max_calls") if k in case}
    pipeline = Pipeline(stages, **options)
    event = Event(**(DATA["event"] | case["event"]))
    results = asyncio.run(
        pipeline.run(
            event,
            schema=SignalSchema.from_dict(SIGNALS["fields"]),
            values=SIGNALS["values"].copy(),
            window=DATA["window"],
        )
    )
    assert event.action == case["event"]["action"]
    assert [f.to_dict() for f in results] == [
        FINDINGS["defaults"] | row for row in case["expect"]
    ]
    assert summarize(results) == case["summary"]
    calls = {s.source: s.model.calls for s in stages if s.model.calls}
    expected = {
        source: [DATA["core"] | SIGNALS["projections"][destination]]
        for source, destination in case["calls"].items()
    }
    assert_json_equal(calls, expected)
