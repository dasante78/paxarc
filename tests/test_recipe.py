import asyncio
import json
from pathlib import Path

import pytest

from paxarc.engine import Event
from paxarc.pipeline import Pipeline
from paxarc.recipe import Reviewer, load_recipe
from paxarc.review import Statistics
from paxarc.signals import Signal, SignalSchema

RECIPE = json.loads((Path(__file__).parents[1] / "compat/recipe.json").read_text())
EVENT = Event(1, "example", "*", 200, 90, 0, "normal", "allow")
VOLUME, SCHEDULE = RECIPE["stages"]


class Schedule:
    def __init__(self):
        self.calls = []

    def analyze(self, signals, prompt):
        self.calls.append((signals, prompt))
        return "normal" if signals.get("scheduled_batch") else "uncertain"


def test_shared_recipe():
    schedule = Schedule()
    registry = {
        "volume": Reviewer("1", Statistics()),
        "schedule": Reviewer("1.5", schedule),
    }
    pipeline = load_recipe(RECIPE, registry)
    assert isinstance(pipeline, Pipeline)
    assert (pipeline.strategy, pipeline.max_calls, pipeline.timeout) == (
        "cascade",
        2,
        1.5,
    )
    assert not schedule.calls
    schema = SignalSchema((Signal("scheduled_batch", "bool"),))
    findings = asyncio.run(
        pipeline.run(EVENT, schema=schema, values={"scheduled_batch": True})
    )
    assert [(f.source, f.label) for f in findings] == [
        ("guard", "normal"),
        ("volume", "suspicious"),
        ("schedule", "normal"),
    ]
    parallel = load_recipe(RECIPE | {"strategy": "parallel"}, registry)
    assert asyncio.run(parallel.run(EVENT))[-1].evidence == ("condition",)
    assert len(schedule.calls) == 1


def test_destination_and_prompt_come_only_from_local_registry():
    schedule = Schedule()
    schedule.remote_required = True
    data = RECIPE | {"stages": [SCHEDULE | {"when": "always"}]}
    with pytest.raises(ValueError, match="remote"):
        load_recipe(data, {"schedule": Reviewer("1.5", schedule)})
    binding = Reviewer("1.5", schedule, destination="remote", prompt="Check schedule")
    pipeline = load_recipe(data, {"schedule": binding})
    assert not schedule.calls
    schema = SignalSchema(
        (Signal("scheduled_batch", "bool"), Signal("tier", "str", ("remote",)))
    )
    values = {"scheduled_batch": True, "tier": "trial"}
    findings = asyncio.run(pipeline.run(EVENT, schema=schema, values=values))
    assert findings[-1].label == "uncertain"
    ((fields, prompt),) = schedule.calls
    assert "scheduled_batch" not in fields and fields["tier"] == "trial"
    assert prompt == "Check schedule"


def test_reject_malformed_input_without_calls():
    schedule = Schedule()
    registry = {
        "schedule": Reviewer("1.5", schedule),
        "alias": Reviewer("1.5", schedule),
        "volume": Reviewer("1", Statistics()),
    }
    invalid = [
        None,
        [],
        json.dumps(RECIPE),
        *(
            RECIPE | {key: value}
            for key, value in [
                ("schema_version", "2.0"),
                ("schema_version", 1),
                ("strategy", "auto"),
                ("max_calls", True),
                ("max_calls", 0.5),
                ("max_calls", 17),
                ("timeout", 0),
                ("timeout", float("inf")),
                ("timeout", False),
                ("stages", {}),
                ("stages", [SCHEDULE] * 17),
                ("endpoint", "invalid"),
            ]
        ),
        RECIPE | {"stages": [SCHEDULE, SCHEDULE]},
        RECIPE | {"stages": [SCHEDULE, SCHEDULE | {"source": "alias"}]},
    ]
    for key in RECIPE:
        row = RECIPE.copy()
        del row[key]
        invalid.append(row)
    bad_stages = [None, {"source": "schedule", "layer": "1.5"}]
    for key, value in [
        ("layer", "1"),
        ("source", "missing"),
        ("source", []),
        ("when", "sometimes"),
        ("prompt", "override"),
        ("model", "override"),
        ("endpoint", "override"),
        ("destination", "remote"),
        ("schema", {}),
        ("signals", {}),
    ]:
        bad_stages.append(SCHEDULE | {key: value})
    invalid.extend(RECIPE | {"stages": [VOLUME, row]} for row in bad_stages)
    for data in invalid:
        with pytest.raises(ValueError):
            load_recipe(data, registry)
    assert not schedule.calls


def test_zero_budget_and_empty_recipe():
    empty = load_recipe(RECIPE | {"stages": []}, {})
    assert len(asyncio.run(empty.run(EVENT))) == 1
    data = RECIPE | {"max_calls": 0.0, "stages": [VOLUME]}
    pipeline = load_recipe(data, {"volume": Reviewer("1", Statistics())})
    assert asyncio.run(pipeline.run(EVENT))[1].evidence == ("budget",)
