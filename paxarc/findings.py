"""Versioned advisory data. No dependency on request handling or policy."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_LAYERS = ("0", "1", "1.5", "2", "3", "4")
_LABELS = ("normal", "suspicious", "uncertain", "unavailable", "skipped")
_RECOMMENDATIONS = ("none", "review", "notify")
_REQUIRED = {"schema_version", "layer", "source", "label"}
_FIELDS = _REQUIRED | {"evidence", "score", "recommendation"}


def _identifier(value: str) -> bool:
    return type(value) is str and _IDENTIFIER.fullmatch(value) is not None


@dataclass(frozen=True)
class Finding:
    """One layer's assessment, with evidence codes and an optional local score."""

    schema_version: ClassVar[str] = "1.0"
    layer: str
    source: str
    label: str
    evidence: tuple[str, ...] = ()
    score: float | None = None
    recommendation: str = "none"

    def __post_init__(self):
        if type(self.layer) is not str or self.layer not in _LAYERS:
            raise ValueError("Invalid layer")
        if not _identifier(self.source):
            raise ValueError("Invalid source identifier")
        if type(self.label) is not str or self.label not in _LABELS:
            raise ValueError("Invalid label")
        if (
            type(self.evidence) is not tuple
            or len(self.evidence) > 16
            or not all(map(_identifier, self.evidence))
        ):
            raise ValueError("Expected up to 16 evidence identifiers")
        if self.score is not None and (
            type(self.score) not in (int, float) or not 0 <= self.score <= 1
        ):
            raise ValueError("Score must be a finite number in [0, 1]")
        if (
            type(self.recommendation) is not str
            or self.recommendation not in _RECOMMENDATIONS
        ):
            raise ValueError("Invalid recommendation")

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "layer": self.layer,
            "source": self.source,
            "label": self.label,
            "evidence": list(self.evidence),
            "score": self.score,
            "recommendation": self.recommendation,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Finding":
        if type(d) is not dict or not _REQUIRED <= d.keys() <= _FIELDS:
            raise ValueError("Missing or unexpected finding fields")
        if (
            type(d["schema_version"]) is not str
            or d["schema_version"] != cls.schema_version
        ):
            raise ValueError("Unsupported finding schema")
        evidence = d.get("evidence", [])
        if type(evidence) is not list or len(evidence) > 16:
            raise ValueError("Expected an array of up to 16 evidence identifiers")
        return cls(
            d["layer"],
            d["source"],
            d["label"],
            tuple(evidence),
            d.get("score"),
            d.get("recommendation", "none"),
        )


def summarize(findings: Iterable[Finding]) -> str:
    """Summarize reported labels without inferring coverage or combining scores."""
    labels = {finding.label for finding in findings}
    if not labels:
        return "unavailable"
    if "suspicious" in labels:
        return "suspicious"
    return "normal" if labels == {"normal"} else "uncertain"
