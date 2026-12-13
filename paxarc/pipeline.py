"""Bounded, advisory reviews of events already recorded by the guard."""

import asyncio
from concurrent.futures import Future
from dataclasses import KW_ONLY, dataclass, field
from inspect import iscoroutinefunction
from threading import BoundedSemaphore, Thread

from .engine import Event
from .findings import Finding
from .review import ChatModel, Model
from .signals import SignalSchema

_MAX_STAGES = 16
_FLAGS = (
    "auth_failure",
    "auth_limit",
    "rate_limit",
    "ownership",
    "adaptive_block",
    "operation_limit",
    "tenant_limit",
    "live_block",
    "live_throttle",
    "live_flag",
    "live_shadow",
)


@dataclass(frozen=True, slots=True)
class Stage:
    """One operator-configured synchronous reviewer."""

    layer: str
    source: str
    model: Model
    destination: str = "local"
    when: str = "always"
    prompt: str = "Review this event"

    def __post_init__(self):
        Finding(self.layer, self.source, "skipped")  # Validate identifiers.
        if self.layer == "0":
            raise ValueError("Layer 0 is reserved for the guard")
        if type(self.destination) is not str or self.destination not in (
            "local",
            "remote",
        ):
            raise ValueError("Invalid review destination")
        if self.destination != "remote" and (
            isinstance(self.model, ChatModel)
            or getattr(self.model, "remote_required", False)
        ):
            raise ValueError("Network reviewers require a remote destination")
        analyze = getattr(self.model, "analyze", None)
        if not callable(analyze) or iscoroutinefunction(analyze):
            raise TypeError("Expected synchronous analyze(signals, prompt)")
        if type(self.when) is not str or self.when not in (
            "always",
            "uncertain",
            "flagged",
        ):
            raise ValueError("Invalid review condition")
        if type(self.prompt) is not str or not 1 <= len(self.prompt) <= 4096:
            raise ValueError("Invalid review prompt")


def _guard_finding(event: Event) -> Finding:
    reason = event.reason
    if reason in ("coordinator_unavailable", "live_unavailable"):
        label = "unavailable"
    elif reason == "reset":
        label = "skipped"
    elif reason == "normal":
        label = "normal"
    elif reason in _FLAGS:
        label = "suspicious"
    else:
        return Finding("0", "guard", "unavailable", ("unknown_reason",))
    return Finding("0", "guard", label, (reason,))


@dataclass(frozen=True, slots=True)
class Pipeline:
    """One call budget per event and a shared concurrency bound across runs."""

    stages: tuple[Stage, ...]
    _: KW_ONLY
    max_calls: int = 4
    timeout: float = 2.0
    strategy: str = "cascade"
    _slots: BoundedSemaphore = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if (
            type(self.stages) is not tuple
            or len(self.stages) > _MAX_STAGES
            or any(type(stage) is not Stage for stage in self.stages)
        ):
            raise ValueError("Expected a tuple of up to 16 stages")
        if type(self.max_calls) is not int or not 0 <= self.max_calls <= _MAX_STAGES:
            raise ValueError("Expected a call limit between 0 and 16")
        if type(self.timeout) not in (float, int) or not 0 < self.timeout <= 60:
            raise ValueError("Expected a positive timeout of at most 60 seconds")
        if type(self.strategy) is not str or self.strategy not in (
            "cascade",
            "parallel",
        ):
            raise ValueError("Invalid review strategy")
        object.__setattr__(self, "_slots", BoundedSemaphore(self.max_calls))

    async def _review(self, stage: Stage, signals: dict) -> Finding:
        def unavailable(code):
            return Finding(stage.layer, stage.source, "unavailable", (code,))

        # A cancelled wait cannot stop synchronous code. The worker owns its
        # slot until it exits, including after a timeout or loop shutdown.
        if not self._slots.acquire(blocking=False):
            return unavailable("capacity")
        result = Future()

        def worker():
            try:
                if not result.set_running_or_notify_cancel():
                    return
                label = stage.model.analyze(signals, stage.prompt)
                if type(label) is str and label in (
                    "normal",
                    "suspicious",
                    "uncertain",
                ):
                    finding = Finding(stage.layer, stage.source, label)
                else:
                    finding = unavailable("invalid_label")
            except (Exception, asyncio.CancelledError):  # noqa: BLE001 - isolate reviewer failures
                finding = unavailable("review_failed")
            finally:
                self._slots.release()
            result.set_result(finding)

        try:
            Thread(target=worker, daemon=True).start()
        except RuntimeError:
            self._slots.release()
            return unavailable("worker_failed")
        try:
            async with asyncio.timeout(self.timeout):
                return await asyncio.wrap_future(result)
        except TimeoutError:
            return unavailable("timeout")

    async def run(
        self,
        event: Event,
        *,
        values: dict | None = None,
        schema: SignalSchema | None = None,
        window: int = 60,
    ) -> tuple[Finding, ...]:
        """Return the guard finding followed by one finding per configured stage."""
        if type(window) is not int or not 1 <= window <= 3600:
            raise ValueError("Invalid review window")
        if any(
            type(n) is not int for n in (event.requests, event.failures, event.status)
        ):
            raise ValueError("Expected numeric event counters and status")
        if type(event.route) is not str or type(event.reason) is not str:
            raise ValueError("Expected string route and reason")
        schema = SignalSchema() if schema is None else schema
        checked = schema.validate({} if values is None else values)
        core = {
            "requests": event.requests,
            "failures": event.failures,
            "status": event.status,
            "sensitive": event.route != "*",
            "window": window,
        }
        guard = _guard_finding(event)
        latest = guard
        flagged = guard.label == "suspicious"
        remaining = self.max_calls

        # Select in configuration order before dispatching parallel work.
        def select(stage):
            nonlocal remaining
            if guard.label == "skipped":
                return "reset"
            if stage.when == "flagged" and not flagged:
                return "condition"
            if stage.when == "uncertain" and latest.label != "uncertain":
                return "condition"
            if not remaining:
                return "budget"
            remaining -= 1
            return None

        async def assess(stage, skip):
            if skip:
                return Finding(stage.layer, stage.source, "skipped", (skip,))
            return await self._review(
                stage, core | schema.project(checked, stage.destination)
            )

        if self.strategy == "parallel":
            results = await asyncio.gather(*(assess(s, select(s)) for s in self.stages))
            return (guard, *results)

        findings = [guard]
        for stage in self.stages:
            finding = await assess(stage, select(stage))
            findings.append(finding)
            if finding.label != "skipped":
                latest = finding
                flagged = flagged or finding.label == "suspicious"
        return tuple(findings)
