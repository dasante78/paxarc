# Decision models for event classification

Choose one of three labels for a recorded event. Paxarc supports TypeSafe Jev and Gemini Decisions. Both integrations use simulated provider responses in automated checks. Each model receives only the fields you approve when using the review pipeline.

## TypeSafe Jev

`DecisionModel` asks TypeSafe's hosted Jev model to choose one advisory label.
Use it when a flagged event needs a second opinion. The guard has already
handled the request and the label cannot change that outcome.

Install the optional dependency from the checkout with
`python -m pip install '.[decision]'`. Supply `TYPESAFE_API_KEY` through the
review worker's environment. Running a review can incur provider charges.
Constructing this pipeline makes no API call.

```python
from paxarc.decision import DecisionModel
from paxarc.pipeline import Pipeline, Stage

stage = Stage(
    "1.5",
    "jev",
    DecisionModel(timeout=1.0),
    destination="remote",
    when="flagged",
    prompt="Assess failed sign-ins in this window. Allow for user error.",
)
pipeline = Pipeline((stage,), max_calls=1, timeout=2.0)
```

In an async review worker, call `await pipeline.run(event, window=policy.window)`
on a recorded event. This example asks Jev only when the guard flags the event.
For a fully local setup, omit this stage.

## What leaves the process

The pipeline requires `destination="remote"`. It sends the configured prompt,
fixed choice descriptions and a state containing `requests`, `failures`,
`status`, `sensitive` and `window`. The `sensitive` flag stands in for the
route. If you supply a schema and values, only [signals](signals.md) explicitly
permitted for `remote` are included. Keep identifiers, secrets and user text
out of the prompt and those values. Calling `analyze` directly bypasses the
pipeline's filtering and transmits the entire dictionary.

## Interpreting the result

The adapter uses the [System One API](https://docs.typesafe.ai/api/system-one)
at `https://api.typesafe.ai` with `jev-latest`. This alias can change over time.
The only accepted choices are `normal`, `suspicious` and `uncertain`. The
pipeline reports `unavailable` for invalid output, a missing SDK or API key,
provider errors and timeouts. An `uncertain` answer means the model selected
that choice. It says nothing about a numerical confidence threshold.

The [SDK client](https://docs.typesafe.ai/sdk/python/api/clients/sync) has
retries disabled and a per-operation timeout of one second by default
(configurable up to 60 seconds). The pipeline separately limits how long it
waits for the stage. A timed-out worker can still finish its network request.

Run `python -m pytest -q tests/test_decision.py` to check the integration
with a simulated SDK, without an API key or network calls.

## Gemini Decisions

Google's [decision model workshop](https://codelabs.developers.google.com/codelabs/discriminative-models) describes the alternative fixed-choice model. The built-in Python REST adapter uses the v1beta Decisions endpoint and the model gemini-decision-1. It requires an explicit remote stage and the worker's GEMINI_API_KEY environment variable. No key is read during import. Provider use can incur charges.

```python
from paxarc import GeminiDecisionModel, Pipeline, Stage

review = Pipeline((
    Stage("1.5", "gemini", GeminiDecisionModel(), destination="remote", when="flagged"),
), max_calls=1, timeout=3)
```

The adapter sends the projected fields serialized as JSON text, a prompt and the same three choices used for Jev. It uses a fixed HTTPS destination, rejects redirects and limits response size. The request shape was compared with google-genai 3.9.0 using a simulated HTTP response. Hosted inference has not been evaluated. A failed call produces an unavailable finding.
