"""Profiles can tune observation. Enforcement is always an owner decision."""

import json
import re
from importlib.resources import files

catalog = files("paxarc").joinpath("profiles")


def available():
    return sorted(p.name[:-5] for p in catalog.iterdir() if p.name.endswith(".json"))


def parse(raw):
    if len(raw) > 8192:
        raise ValueError("Profile too large")
    p = json.loads(raw)
    keys = {
        "id",
        "version",
        "title",
        "summary",
        "limit",
        "failures",
        "window",
        "review",
        "prompt",
    }
    if not isinstance(p, dict) or set(p) != keys or p["version"] != "1.0":
        raise ValueError("Expected a Paxarc 1.0 profile")
    if not all(
        isinstance(p[k], str) and 0 < len(p[k]) <= 600
        for k in ("id", "title", "summary", "review", "prompt")
    ) or not re.fullmatch("[a-z0-9-]{1,48}", p["id"]):
        raise ValueError("Invalid profile metadata")
    for key, high in [("limit", 100000), ("failures", 500), ("window", 3600)]:
        if type(p[key]) is not int or not 1 <= p[key] <= high:
            raise ValueError(key)
    if p["review"] not in ("none", "statistics", "fast", "reasoning", "cascade"):
        raise ValueError("Unsupported advisory strategy")
    return p


def profile(name="rules-only"):
    if name not in available():
        raise ValueError("Unknown bundled profile")
    return parse(catalog.joinpath(name + ".json").read_text(encoding="utf8"))
