"""Bind a parsed JSON recipe to an application's trusted reviewers."""

from dataclasses import dataclass

from .pipeline import _MAX_STAGES, Pipeline, Stage
from .review import Model

_FIELDS = {"schema_version", "strategy", "max_calls", "timeout", "stages"}
_STAGE_FIELDS = {"layer", "source", "when"}


@dataclass(frozen=True, slots=True)
class Reviewer:
    """Application-owned settings for one allowed source."""

    layer: str
    model: Model
    destination: str = "local"
    prompt: str = "Review this event"


def _check_fields(row, expected):
    if (
        type(row) is not dict
        or len(row) != len(expected)
        or any(type(key) is not str or key not in expected for key in row)
    ):
        raise ValueError("Missing or unexpected recipe fields")


def load_recipe(data: object, registry: dict[str, Reviewer]) -> Pipeline:
    """Validate decoded JSON and return a pipeline without running any reviewers."""
    _check_fields(data, _FIELDS)
    version = data["schema_version"]
    if type(version) is not str or version != "1.0":
        raise ValueError("Unsupported recipe schema")
    rows = data["stages"]
    if type(rows) is not list or len(rows) > _MAX_STAGES:
        raise ValueError("Expected an array of up to 16 stages")
    if type(registry) is not dict:
        raise TypeError("Expected a dictionary of reviewers")

    stages = []
    used = set()
    for row in rows:
        _check_fields(row, _STAGE_FIELDS)
        source, layer = row["source"], row["layer"]
        if type(source) is not str or type(layer) is not str:
            raise ValueError("Expected string source and layer")
        reviewer = registry.get(source)
        if type(reviewer) is not Reviewer or reviewer.layer != layer:
            raise ValueError("Reviewer unavailable for this layer")
        if id(reviewer.model) in used:
            raise ValueError("Duplicate reviewer")
        used.add(id(reviewer.model))
        stages.append(
            Stage(
                layer=reviewer.layer,
                source=source,
                model=reviewer.model,
                destination=reviewer.destination,
                prompt=reviewer.prompt,
                when=row["when"],
            )
        )

    limit = data["max_calls"]
    # JSON numbers such as 2.0 decode as integers in JavaScript.
    if type(limit) is float and limit.is_integer():
        limit = int(limit)
    return Pipeline(
        tuple(stages),
        strategy=data["strategy"],
        max_calls=limit,
        timeout=data["timeout"],
    )
