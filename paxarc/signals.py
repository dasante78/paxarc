"""Typed, optional application signals with per-destination permissions."""

import math
import re
from dataclasses import dataclass

_MAX_FIELDS = 32
_DESTINATIONS = {"local", "log", "remote"}
_RESERVED = {
    "schema_version",
    "signals",
    "requests",
    "failures",
    "status",
    "sensitive",
    "window",
    "actor",
    "route",
    "path",
    "reason",
    "action",
    "timestamp",
    "retry",
}
_CREDENTIAL = re.compile(
    r"password|passwd|passphrase|secret|authorization|cookie|credential|"
    r"apikey|accesskey|privatekey|sessionid|bearer|token|"
    r"^(?:auth|session|pwd|pass|jwt|key|pin|otp|csrf|xsrf)$"
)


def _check_destination(destination: str) -> None:
    if type(destination) is not str or destination not in _DESTINATIONS:
        raise ValueError("Unknown signal destination")


@dataclass(frozen=True, slots=True)
class Signal:
    name: str
    kind: str
    destinations: tuple[str, ...] = ("local",)

    def __post_init__(self):
        if (
            type(self.name) is not str
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", self.name)
            or self.name in _RESERVED
            or _CREDENTIAL.search(self.name.replace("_", ""))
        ):
            raise ValueError("Invalid or reserved signal name")
        if type(self.kind) is not str or self.kind not in (
            "bool",
            "int",
            "float",
            "str",
        ):
            raise ValueError("Unknown signal kind")
        targets = self.destinations
        if type(targets) is not tuple or not 1 <= len(targets) <= len(_DESTINATIONS):
            raise ValueError("Use a nonempty tuple of signal destinations")
        for target in targets:
            _check_destination(target)
        if len(set(targets)) != len(targets):
            raise ValueError("Duplicate signal destination")

    def accepts(self, value: object) -> bool:
        if self.kind == "bool":
            return type(value) is bool
        if self.kind == "int":
            return type(value) is int and -(2**53) < value < 2**53
        if self.kind == "float":
            return type(value) is float and math.isfinite(value)
        return type(value) is str and len(value) <= 128 and value.isprintable()


@dataclass(frozen=True, slots=True)
class SignalSchema:
    fields: tuple[Signal, ...] = ()

    def __post_init__(self):
        if type(self.fields) is not tuple or len(self.fields) > _MAX_FIELDS:
            raise ValueError("Use a tuple of at most 32 signals")
        if any(type(field) is not Signal for field in self.fields):
            raise ValueError("Expected Signal definitions")
        if len({field.name for field in self.fields}) != len(self.fields):
            raise ValueError("Duplicate signal name")

    def validate(self, values: dict) -> dict:
        """Check all supplied values and return a copy for trusted callers."""
        if type(values) is not dict or len(values) > len(self.fields):
            raise ValueError("Invalid signal mapping")
        result = values.copy()
        if any(type(key) is not str for key in result):
            raise ValueError("Invalid signal key")
        fields = {field.name: field for field in self.fields}
        for name, value in result.items():
            if name not in fields:
                raise ValueError("Undeclared signal")
            if not fields[name].accepts(value):
                raise ValueError("Invalid signal type or value")
        return result

    def project(self, values: dict, destination: str) -> dict:
        """Validate first, then select only explicitly permitted fields."""
        _check_destination(destination)
        checked = self.validate(values)
        return {
            field.name: checked[field.name]
            for field in self.fields
            if destination in field.destinations and field.name in checked
        }

    @classmethod
    def from_dict(cls, data: list[dict]) -> "SignalSchema":
        if type(data) is not list or len(data) > _MAX_FIELDS:
            raise ValueError("Expected a list of at most 32 signals")
        fields = []
        for row in data:
            if (
                type(row) is not dict
                or len(row) > 3
                or any(type(key) is not str for key in row)
                or not {"name", "kind"}
                <= row.keys()
                <= {"name", "kind", "destinations"}
            ):
                raise ValueError("Invalid signal definition")
            targets = row.get("destinations", ["local"])
            if type(targets) is not list or len(targets) > len(_DESTINATIONS):
                raise ValueError("Expected a list of signal destinations")
            fields.append(Signal(row["name"], row["kind"], tuple(targets)))
        return cls(tuple(fields))

    def to_dict(self) -> list[dict]:
        return [
            {
                "name": field.name,
                "kind": field.kind,
                "destinations": list(field.destinations),
            }
            for field in self.fields
        ]
