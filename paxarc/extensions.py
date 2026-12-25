"""In-process extension points for a single service. Only trusted code belongs here."""

import inspect
import re
import threading
from collections import Counter, deque
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

_NAME = re.compile(r"[a-z][a-z0-9-]{0,19}")
_LABEL = re.compile(r"[a-z][a-z0-9_.-]{0,47}")
_TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .,()_-]{0,159}")
_FIELDS = (
    "resource",
    "method",
    "game",
    "actions",
    "count",
    "bytes_sent",
    "window_seconds",
    "moves_count",
    "elapsed_seconds",
)


def _valid(pattern, value):
    return type(value) is str and pattern.fullmatch(value)


def _invoke(callback, event):
    value = callback(deepcopy(event))
    if inspect.isawaitable(value):
        if inspect.iscoroutine(value):
            value.close()
        raise TypeError("Python extensions must be synchronous")
    return value


class _Destination:
    """Bound each sink separately. Start a short-lived worker only when needed."""

    def __init__(self, callback):
        self.callback = callback
        self.pending = deque()
        self.running = False
        self.errors = 0
        self.dropped = 0


class Extensions:
    """Register at startup, share across components of one service, then reuse."""

    def __init__(self, *, service, mode="observe"):
        if not _valid(re.compile(r"[A-Za-z0-9_.-]{1,80}"), service):
            raise ValueError("Use a short service label")
        if mode not in ("observe", "enforce"):
            raise ValueError("Choose observe or enforce")
        self._service = service
        self._mode = mode
        self._sealed = False
        self._decoys = {}
        self._detectors = {}
        self._policies = {}
        self._destinations = {}
        self._failures = Counter()
        self._local = threading.local()
        self._condition = threading.Condition()

    def _add(self, registry, name, value):
        if self._sealed:
            raise RuntimeError("Register extensions before first use")
        if not _valid(_NAME, name) or name in registry or len(registry) >= 16:
            raise ValueError("Choose up to 16 distinct short extension names per kind")
        if registry is not self._decoys:
            if not callable(value) or inspect.iscoroutinefunction(value):
                raise TypeError("Provide a synchronous callback")
            if registry is self._destinations:
                value = _Destination(value)
        registry[name] = value
        return self

    def decoy(self, name, page):
        """Snapshot one inert fictional record. No routes, handlers or templates."""
        if (
            type(page) is not dict
            or page.keys() != {"title", "data"}
            or not _valid(_TEXT, page["title"])
            or type(page["data"]) is not dict
            or not 1 <= len(page["data"]) <= 12
            or not all(
                _valid(_NAME, key) and _valid(_TEXT, value)
                for key, value in page["data"].items()
            )
        ):
            raise ValueError("Use a title and 1–12 short fictional text fields")
        return self._add(self._decoys, name, deepcopy(page))

    def detector(self, name, callback):
        return self._add(self._detectors, name, callback)

    def destination(self, name, callback):
        return self._add(self._destinations, name, callback)

    def policy(self, name, callback):
        return self._add(self._policies, name, callback)

    def _drain(self, sink):
        self._local.active = True
        while True:
            with self._condition:
                event = sink.pending[0]
            try:
                _invoke(sink.callback, event)
            except Exception:  # noqa: BLE001 - isolate destination failures
                with self._condition:
                    sink.errors += 1
            with self._condition:
                sink.pending.popleft()
                if not sink.pending:
                    self._condition.notify_all()
                    # Reuse the same worker during a burst, then retire when idle.
                    if not self._condition.wait_for(lambda: sink.pending, timeout=1):
                        sink.running = False
                        return

    def _enqueue(self, event):
        with self._condition:
            for sink in self._destinations.values():
                if len(sink.pending) >= 32:
                    sink.dropped += 1
                    continue
                sink.pending.append(event)
                if not sink.running:
                    try:
                        threading.Thread(
                            target=self._drain, args=(sink,), daemon=True
                        ).start()
                        sink.running = True
                    except RuntimeError:
                        sink.pending.clear()
                        sink.dropped += 1
                elif len(sink.pending) == 1:
                    self._condition.notify_all()

    def flush(self, timeout=3):
        """Wait up to timeout seconds for local queues. Check stats for failures."""
        with self._condition:
            return self._condition.wait_for(
                lambda: not any(s.pending for s in self._destinations.values()), timeout
            )

    def stats(self):
        with self._condition:
            return {
                "failures": dict(self._failures),
                "destinations": {
                    name: {
                        "pending": len(s.pending),
                        "errors": s.errors,
                        "dropped": s.dropped,
                    }
                    for name, s in self._destinations.items()
                },
            }

    def _evaluate(self, rules, kind, event):
        hits, errors = [], []
        for name, callback in rules.items():
            try:
                result = _invoke(callback, event)
                if type(result) is not bool:
                    raise TypeError("Rules must return a boolean")
                if result:
                    hits.append(name)
            except Exception:  # noqa: BLE001 - never leak callback exceptions
                errors.append(f"{kind}.{name}")
        event["errors"].extend(errors)
        return hits

    def _dispatch(self, kind, evidence, correlation, at):
        self._sealed = True
        operation = kind == "paxarc.operation"
        if getattr(self._local, "active", False):
            if operation:
                raise RuntimeError("Do not call blocked from a callback")
            return
        self._local.active = True
        try:
            event = {
                "version": 1,
                "id": uuid4().hex,
                "type": kind,
                "at": at,
                "service": self._service,
                "correlation": correlation,
                "evidence": evidence,
                "matches": [],
                "vetoes": [],
                "errors": [],
                "decision": None,
                "mode": self._mode if operation else None,
            }
            event["matches"] = self._evaluate(self._detectors, "detector", event)
            if operation:
                event["vetoes"] = self._evaluate(self._policies, "policy", event)
                event["decision"] = "no_veto"
                if event["vetoes"] or (self._policies and event["errors"]):
                    event["decision"] = (
                        "block" if self._mode == "enforce" else "would_block"
                    )
            if event["errors"]:
                with self._condition:
                    self._failures.update(event["errors"])
            self._enqueue(event)
            return event
        finally:
            self._local.active = False

    def _accept(self, record):
        # Project individual SDK-owned fields. Never forward the record itself.
        correlation = {"activity_id": record["id"]}
        if "timeline" in record:
            correlation["timeline_id"] = record["timeline"]["id"]
        if "group" in record:
            correlation["group"] = record["group"]
        evidence = {key: record[key] for key in _FIELDS if key in record}
        self._dispatch(record["event"], evidence, correlation, record["at"])

    def _emit(self, kind, evidence):
        at = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return self._dispatch(kind, evidence, {"activity_id": uuid4().hex}, at)

    def test(self):
        """Send one synthetic event to the registered destinations."""
        return deepcopy(self._emit("paxarc.test", {}))

    def blocked(self, operation, signals=()):
        """Additional veto only. Call after authentication and authorization."""
        if (
            not _valid(_LABEL, operation)
            or type(signals) not in (tuple, list)
            or len(signals) > 16
            or not all(_valid(_LABEL, x) for x in signals)
            or len(set(signals)) != len(signals)
        ):
            raise ValueError("Use fixed server-owned operation and signal labels")
        event = self._emit(
            "paxarc.operation", {"operation": operation, "signals": list(signals)}
        )
        return event["decision"] == "block"


def bind_extensions(extensions, service):
    if extensions is None:
        return {}
    if not isinstance(extensions, Extensions) or extensions._service != service:
        raise ValueError("Use Extensions for this service")
    extensions._sealed = True
    return {"x-" + key: deepcopy(value) for key, value in extensions._decoys.items()}
