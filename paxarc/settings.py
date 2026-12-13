"""Shared application and operator settings. No imports of model SDKs at startup."""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from .engine import Policy
from .profiles import profile
from .providers import PROVIDERS


@dataclass(frozen=True)
class Settings:
    mode: str = "monitor"
    profile: str = "rules-only"
    provider: str = "statistics"
    model: str | None = None
    local_only: bool = True
    max_tokens: int = 256
    calls: int = 10
    timeout: float = 8.0
    budget: int = 0
    cost_per_call: int = 0
    inline: str = "off"
    action: str = "flag"
    fallback: str = "flag"
    latency_ms: int = 200

    def __post_init__(self):
        if (
            self.mode not in ("monitor", "alert", "protect")
            or self.provider not in PROVIDERS
        ):
            raise ValueError("Unknown mode or provider")
        if self.inline not in ("off", "shadow", "enforce") or any(
            item not in ("allow", "flag", "block", "throttle")
            for item in (self.action, self.fallback)
        ):
            raise ValueError("Unknown inline mode or action")
        if self.model is not None and (
            type(self.model) is not str
            or not self.model.strip()
            or len(self.model) > 200
        ):
            raise ValueError("Invalid model ID")
        if type(self.local_only) is not bool or (
            self.local_only and self.provider not in ("statistics", "ollama")
        ):
            raise ValueError("Hosted review requires explicit permission")
        for name, low, high in (
            ("latency_ms", 1, 60000),
            ("max_tokens", 1, 4096),
            ("calls", 0, 100000),
            ("budget", 0, 10**9),
            ("cost_per_call", 0, 10**9),
        ):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{name} must be an integer from {low} to {high}")
        if bool(self.budget) != bool(self.cost_per_call):
            raise ValueError("Set both budget and cost_per_call in the same units")
        if type(self.timeout) not in (float, int) or not 0 < self.timeout <= 60:
            raise ValueError("Invalid timeout")
        if type(self.profile) is not str:
            raise ValueError("Invalid profile")
        profile(self.profile)

    def save(self, directory):
        with (Path(directory) / "settings.json").open("x", encoding="utf8") as stream:
            json.dump(asdict(self), stream, indent=2)
            stream.write("\n")

    @classmethod
    def load(cls, directory):
        root = Path(directory)
        target = root / "settings.json"
        if target.is_symlink() or not target.is_file() or target.stat().st_size > 8192:
            raise ValueError("Expected private settings.json from paxarc setup")
        data = json.loads(target.read_text(encoding="utf8"))
        if type(data) is not dict or data.keys() - cls.__dataclass_fields__.keys():
            raise ValueError("Unexpected settings field")
        for name, env in (
            ("mode", "PAXARC_MODE"),
            ("model", "PAXARC_MODEL"),
            ("provider", "PAXARC_PROVIDER"),
        ):
            if os.getenv(env):
                data[name] = os.environ[env]
        return cls(**data)


def state_dir(directory=None):
    return Path(directory or os.getenv("PAXARC_HOME") or ".paxarc")


def guard_options(scope, *, directory=None, sensitive=()):
    """For protect(app, **guard_options(scope)). The app supplies trusted scope."""
    from .adaptive import Defense

    root = state_dir(directory)
    settings = Settings.load(root)
    options = {
        "policy": Policy.from_profile(
            settings.profile, mode=settings.mode, sensitive=tuple(sensitive)
        ),
        "defense": Defense(root / "defense.sqlite", create=False),
        "scope": scope,
    }
    if settings.inline != "off":
        from .live import Live
        from .providers import create_reviewer

        if not sensitive:
            raise ValueError("Inline settings require explicit sensitive paths")
        model = create_reviewer(
            settings.provider,
            model=settings.model,
            local_only=settings.local_only,
            timeout=min(settings.latency_ms / 1000, settings.timeout),
            max_tokens=settings.max_tokens,
        )
        check = Live(
            model,
            budget=settings.budget,
            cost_per_call=settings.cost_per_call,
            local_only=settings.local_only,
            action=settings.action,
            fallback=settings.fallback,
            shadow=settings.inline == "shadow",
            timeout=settings.latency_ms / 1000,
            calls=settings.calls,
        )
        options["live"] = dict.fromkeys(options["policy"].sensitive, check)
    return options
