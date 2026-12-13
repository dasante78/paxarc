"""Optional request-time review. The application always owns authorization."""

from asyncio import CancelledError
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from inspect import iscoroutinefunction
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import urlsplit

from .behavior import Behavior
from .providers import Budgeted, create_reviewer
from .review import ChatModel
from .signals import SignalSchema

_PROMPT = (
    "Classify only the supplied pre-response web request measurements. "
    "Choose uncertain when there is insufficient evidence. Do not authorize access."
)
_ACTIONS = ("allow", "flag", "throttle", "block")


@dataclass(frozen=True, slots=True)
class LiveDecision:
    """A bounded audit record. No actor IDs, model text or raw custom fields."""

    label: str
    action: str
    shadow: bool
    reason: str
    labels: tuple[str, ...]
    elapsed_ms: int
    risk: int | None
    evidence: tuple[str, ...]
    failure: str | None


@dataclass(frozen=True, slots=True)
class _Result:
    decision: LiveDecision
    behavior: Behavior | None
    observation: object | None

    def finish(self, status):
        if self.observation is not None:
            self.behavior._finish(self.observation, self.decision.label, status)


def _remote(model, local_only):
    if not callable(getattr(model, "analyze", None)) or iscoroutinefunction(
        model.analyze
    ):
        raise TypeError("Provide a synchronous analyze(signals, prompt) reviewer")
    while isinstance(model, Budgeted):
        model = model.reviewer
    remote = isinstance(model, ChatModel) or getattr(model, "remote_required", False)
    if remote and local_only:
        loopback = (
            isinstance(model, ChatModel)
            and model.ollama
            and urlsplit(model.endpoint).hostname in ("127.0.0.1", "::1")
            and not model.model.strip().lower().endswith(("-cloud", ":cloud"))
        )
        if not loopback:
            raise ValueError("Hosted live checks require local_only=False")
    return bool(remote)


class Live:
    """Opt-in inline reviewers with one total deadline and a bounded worker pool."""

    def __init__(
        self,
        reviewer=None,
        *,
        action="flag",
        shadow=True,
        timeout=0.2,
        retry=30,
        fallback="flag",
        calls=100,
        cost_per_call=0,
        budget=0,
        concurrency=4,
        escalate=None,
        behavior=None,
        volume=None,
        learn=None,
        schema=None,
        values=None,
        local_only=True,
        share_behavior=False,
    ):
        if action not in _ACTIONS or fallback not in _ACTIONS:
            raise ValueError("Choose allow, flag, throttle or block")
        if any(type(v) is not bool for v in (shadow, local_only, share_behavior)):
            raise TypeError("Use boolean shadow, local_only and share_behavior")
        if type(timeout) not in (int, float) or not 0.001 <= timeout <= 60:
            raise ValueError("Expected a timeout in seconds up to 60")
        for name, value, low, high in (
            ("retry", retry, 1, 3600),
            ("calls", calls, 0, 100000),
            ("concurrency", concurrency, 1, 128),
            ("cost_per_call", cost_per_call, 0, 10**9),
            ("budget", budget, 0, 10**9),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"Expected {name} in {low}..{high}")
        if bool(cost_per_call) != bool(budget):
            raise ValueError("Set cost_per_call and budget in the same units")
        if behavior is not None and not isinstance(behavior, Behavior):
            raise TypeError("Provide Behavior for behavioral analysis")
        for callback in volume, learn:
            if callback is not None and (
                behavior is None
                or not callable(callback)
                or iscoroutinefunction(callback)
            ):
                raise TypeError(
                    "Use synchronous volume and learn callbacks with Behavior"
                )
        if (schema is None) != (values is None) or (
            schema is not None
            and (
                not isinstance(schema, SignalSchema)
                or not callable(values)
                or iscoroutinefunction(values)
            )
        ):
            raise TypeError("Pair a SignalSchema with a values(request) callback")
        if reviewer is None and (behavior is None or escalate is not None):
            raise ValueError("Provide an inline reviewer or a standalone Behavior")
        self.action, self.fallback, self.shadow = action, fallback, shadow
        self.timeout, self.retry = timeout, retry
        self.behavior, self.volume, self.learn = behavior, volume, learn
        self.schema, self.values = schema, values
        self._remote_behavior = share_behavior
        self._local_only = local_only
        self._models = tuple(
            (model, _remote(model, local_only))
            for model in (reviewer, escalate)
            if model is not None
        )
        self._limit = min(calls, budget // cost_per_call) if cost_per_call else calls
        self._used = 0
        self._lock = Lock()
        self._semaphore = BoundedSemaphore(concurrency)
        self._pool = ThreadPoolExecutor(
            max_workers=concurrency, thread_name_prefix="paxarc-live"
        )
        self._decisions = deque(maxlen=1000)

    @property
    def decisions(self):
        with self._lock:
            return tuple(self._decisions)

    @property
    def used(self):
        with self._lock:
            return self._used

    def close(self):
        """Stop accepting model work. In-flight calls retain their reservations."""
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _ask(self, model, data, deadline):
        if deadline <= monotonic():
            return "unavailable", "timeout"
        if not self._semaphore.acquire(blocking=False):
            return "unavailable", "busy"
        with self._lock:
            if self._used >= self._limit:
                self._semaphore.release()
                return "unavailable", "budget"
            self._used += 1

        def infer():
            if monotonic() >= deadline:
                raise TimeoutError
            return model.analyze(data, _PROMPT)

        try:
            task = self._pool.submit(infer)
        except RuntimeError:
            self._semaphore.release()
            return "unavailable", "closed"
        # A timeout does not stop a running model. Keep the slot reserved until it exits.
        task.add_done_callback(lambda _: self._semaphore.release())
        try:
            label = task.result(timeout=max(0, deadline - monotonic()))
        except TimeoutError:
            task.cancel()
            return "unavailable", "timeout"
        except (Exception, CancelledError):  # noqa: BLE001 - isolate reviewer errors and omit private details
            return "unavailable", "provider"
        if monotonic() > deadline:
            return "unavailable", "timeout"
        if type(label) is not str or label not in ("normal", "suspicious", "uncertain"):
            return "unavailable", "invalid"
        return label, None

    def evaluate(self, request, target, actor, route, core):
        start = monotonic()
        labels = []
        observation = risk = failure = None
        evidence = ()
        try:
            if self.behavior is not None:
                observation = self.behavior._observe(
                    target,
                    actor,
                    route,
                    core["window"],
                    self.volume(request) if self.volume is not None else 0,
                    self.learn(request) if self.learn is not None else True,
                )
                risk, evidence = observation.features["risk"], observation.reasons
            extra = (
                self.schema.validate(self.values(request))
                if self.schema is not None
                else {}
            )
            if observation and extra.keys() & observation.features.keys():
                raise ValueError("Behavior signal conflict")
            if not self._models:
                labels.append(
                    "suspicious" if risk >= self.behavior.threshold else "normal"
                )
            for model, remote in self._models:
                if _remote(model, self._local_only) != remote:
                    raise ValueError("Reviewer destination changed")
                data = core.copy()
                if self.schema is not None:
                    data.update(
                        self.schema.project(extra, "remote" if remote else "local")
                    )
                if observation and (not remote or self._remote_behavior):
                    data.update(observation.features)
                label, failure = self._ask(model, data, start + self.timeout)
                labels.append(label)
                if label != "uncertain":
                    break
        except Exception:  # noqa: BLE001 - untrusted enrichment errors use the configured fallback
            labels.append("unavailable")
            failure = "context"
        label = labels[-1]
        action = {"normal": "allow", "suspicious": self.action}.get(
            label, self.fallback
        )
        reason = "normal"
        if action != "allow":
            if label != "suspicious" and (self.shadow or action == "flag"):
                reason = "live_unavailable"
            elif self.shadow:
                reason = "live_shadow"
            else:
                reason = "live_" + action
        result = LiveDecision(
            label,
            action,
            self.shadow,
            reason,
            tuple(labels),
            round((monotonic() - start) * 1000),
            risk,
            evidence,
            failure,
        )
        with self._lock:
            self._decisions.append(result)
        return _Result(result, self.behavior, observation)


def _configure(live, ai, model, local_only, live_options, max_tokens):
    if type(local_only) is not bool:
        raise TypeError("Expected local_only to be a boolean")
    if ai is not None:
        if live is not None:
            raise ValueError("Use either ai or live")
        options = {} if live_options is None else live_options
        if type(options) is not dict or options.keys() & {"local_only", "reviewer"}:
            raise ValueError("Use live_options for inline settings only")
        if ai == "behavior":
            if model is not None or max_tokens is not None:
                raise ValueError("The local behavior check uses no model ID or tokens")
            if "behavior" not in options:
                options = {**options, "behavior": Behavior()}
            return Live(**options)
        return Live(
            create_reviewer(
                ai,
                model=model,
                local_only=local_only,
                max_tokens=256 if max_tokens is None else max_tokens,
                timeout=options.get("timeout", 0.2),
            ),
            local_only=local_only,
            **options,
        )
    if model is not None or max_tokens is not None or live_options is not None:
        raise ValueError("Pair model, max_tokens and live_options with ai")
    if live is None or isinstance(live, Live):
        return live
    if (
        type(live) is dict
        and live
        and all(
            type(path) is str and path.startswith("/") and isinstance(value, Live)
            for path, value in live.items()
        )
    ):
        return live.copy()
    raise TypeError("Use Live or a nonempty mapping from exact paths to Live")
