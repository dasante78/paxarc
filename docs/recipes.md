# Share a review pipeline

Save the order, conditions and call limits in [one JSON file](../compat/recipe.json).
Each application supplies the trusted reviewers by name. Loading the decoded
JSON returns a [Pipeline](pipeline.md) without opening files, importing
reviewers or invoking a model.

The example checks request volume, then checks the schedule if the guard or
volume check flagged the event. With 90 requests in a scheduled batch, both
SDKs return `normal`, `suspicious`, `normal`. The guard decision stays intact.

## Python

Run from the repository root.

```python
import asyncio
import json
from pathlib import Path

from paxarc.engine import Event
from paxarc.recipe import Reviewer, load_recipe
from paxarc.review import Statistics
from paxarc.signals import Signal, SignalSchema


class Schedule:
    def analyze(self, signals, prompt):
        return "normal" if signals.get("scheduled_batch") else "uncertain"


data = json.loads(Path("compat/recipe.json").read_text())
pipeline = load_recipe(data, {
    "volume": Reviewer("1", Statistics()),
    "schedule": Reviewer("1.5", Schedule()),
})
event = Event(1, "example", "*", 200, 90, 0, "normal", "allow")
schema = SignalSchema((Signal("scheduled_batch", "bool"),))
findings = asyncio.run(pipeline.run(
    event, schema=schema, values={"scheduled_batch": True}
))
print([f.label for f in findings])
```

## Node.js

Run as an ES module from `sdk/js`.

```js
import { readFileSync } from "node:fs";
import { SignalSchema } from "@paxarc/basic/contracts";
import { Statistics } from "@paxarc/basic/pipeline";
import { loadRecipe } from "@paxarc/basic/recipe";

const data = JSON.parse(readFileSync("../../compat/recipe.json", "utf8"));
const pipeline = loadRecipe(data, {
  volume: { layer: "1", model: new Statistics() },
  schedule: {
    layer: "1.5",
    model: { analyze: signals => signals.scheduled_batch ? "normal" : "uncertain" },
  },
});
const event = { requests: 90, failures: 0, status: 200, route: "*", reason: "normal" };
const schema = new SignalSchema([{ name: "scheduled_batch", kind: "bool" }]);
const findings = await pipeline.run(event, { schema, values: { scheduled_batch: true } });
console.log(findings.map(f => f.label));
```

## Version 1.0

All fields are required. The loaders reject extra fields and unknown sources.

| Field | Allowed value |
| --- | --- |
| `schema_version` | String `"1.0"` |
| `strategy` | `cascade` or `parallel` |
| `max_calls` | Integer 0–16, shared as the per-event attempt limit and pipeline concurrency limit |
| `timeout` | Seconds per attempt, greater than 0 and at most 60 |
| `stages` | Array of 0–16 entries in execution and budget order |
| `stages[].layer` | String `1`, `1.5`, `2`, `3` or `4` matching the registered layer |
| `stages[].source` | Registered [source identifier](findings.md). A model instance may appear only once, even under aliases |
| `stages[].when` | `always`, `flagged` or `uncertain`. Parallel conditions see only the guard |

## Application controls

Build the registry in trusted application code as a Python dictionary or a
plain JavaScript object. Each entry fixes the layer, model, destination
(default `local`) and prompt (default `Review this event`). Keep endpoints,
credentials, prompts and [signal permissions](signals.md) in the application.
Any network reviewer, including loopback, requires an explicit `remote`
destination. Custom models are trusted code.

**Give each recipe only reviewers it may run on every event.** A recipe can
select `always`, reorder checks and use the full supported budget. Omit remote
reviewers to keep a pipeline offline. Set any stricter spending or timing
limits in the application before running a pipeline. Reuse the loaded instance
to share its concurrency limit. A timeout can leave underlying work running.

The loader validates the object produced by a JSON parser. Apply input size
limits before decoding. Repeated JSON keys may already have been collapsed
by the parser.

## Verify the example

From the repository root, replay the synthetic example and rejection checks
with `python -m pytest -q tests/test_recipe.py` and
`node --test sdk/js/test/recipe.test.js`. Both suites use in-memory reviewers,
including the destination isolation check.
