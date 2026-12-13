import asyncio
import json
import logging
import math
import sqlite3
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass, field, replace
from hashlib import blake2s
from secrets import token_bytes
from threading import Lock
from time import monotonic, time

from .profiles import profile

logger = logging.getLogger("paxarc")


@dataclass(frozen=True)
class Policy:
    mode: str = "monitor"
    limit: int = 120
    failures: int = 5
    window: int = 60
    sensitive: tuple[str, ...] = ()
    capacity: int = 10000

    def __post_init__(self):
        if self.mode not in ("monitor", "alert", "protect"):
            raise ValueError("Unknown mode")
        for value, maximum in (
            (self.limit, 100000),
            (self.failures, 500),
            (self.window, 3600),
            (self.capacity, 100000),
        ):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Invalid policy bounds")
        if not isinstance(self.sensitive, tuple) or not all(
            isinstance(r, str) and r.startswith("/") for r in self.sensitive
        ):
            raise ValueError("Use a tuple of exact paths")

    @classmethod
    def from_profile(cls, name, **overrides):
        p = profile(name)
        return cls(**({k: p[k] for k in ("limit", "window", "failures")} | overrides))


@dataclass(frozen=True)
class Event:
    timestamp: int
    actor: str
    route: str
    status: int
    requests: int
    failures: int
    reason: str
    action: str
    retry: int = 0
    signals: dict = field(default_factory=dict, hash=False)
    schema_version: str = "1.0"

    def __post_init__(self):
        if self.schema_version != "1.0":
            raise ValueError("Unsupported event schema")


@dataclass
class Bucket:
    expires: float
    requests: int = 0
    failures: int = 0


@dataclass(frozen=True)
class _ScopedRequest:
    # A different ticket belongs to each in-flight request, even if they
    # share a local counter or a window expires before the response arrives.
    bucket: Bucket
    ticket: dict


def classify(policy, count, failed, denied):
    if denied:
        return "ownership"
    if failed >= policy.failures:
        return "auth_limit"
    if count > policy.limit:
        return "rate_limit"
    return "normal"


def block_status(reason, retry):
    if reason == "coordinator_unavailable":
        return 503
    return 429 if retry else 403


class Guard:
    """Fixed windows per principal and configured path, bounded to one process."""

    def __init__(
        self,
        policy=None,
        *,
        clock=monotonic,
        sink=None,
        principal=None,
        denied=None,
        signal_schema=None,
        signal_provider=None,
        inbox=None,
        defense=None,
        scope=None,
        on_defense_event=None,
    ):
        self.policy = policy or Policy()
        self.clock, self.sink, self.principal, self.denied = (
            clock,
            sink,
            principal,
            denied,
        )
        if (signal_schema is None) != (signal_provider is None):
            raise ValueError("Pair signal_schema with signal_provider")
        self.signal_schema = signal_schema
        self.signal_provider = signal_provider
        self.inbox = inbox
        if (defense is None) != (scope is None):
            raise ValueError("Pair defense with a trusted scope hook")
        if defense is not None and not all(
            callable(fn)
            for fn in (
                scope,
                getattr(defense, "before", None),
                getattr(defense, "record", None),
            )
        ):
            raise TypeError("Expected a defense store and a callable scope hook")
        if on_defense_event is not None and (
            defense is None or not callable(on_defense_event)
        ):
            raise TypeError("A defense event hook requires a defense store")
        self.defense = defense
        self.offload = getattr(defense, "offload", False)
        self.scope = scope
        self.on_defense_event = on_defense_event
        self._key = token_bytes(32)
        self._lock = Lock()
        self._buckets = OrderedDict()
        self.events = deque(maxlen=1000)

    def emit(self, event):
        with self._lock:
            self.events.append(event)
        if self.policy.mode != "monitor" and event.reason != "normal":
            logger.warning("Paxarc %s", json.dumps(asdict(event)))
        if self.sink:
            try:
                self.sink(replace(event, signals=event.signals.copy()))
            except Exception:  # noqa: BLE001 — isolate failures in operator callbacks
                logger.error("Paxarc event sink failed")

    def reset(self):
        with self._lock:
            self._buckets.clear()
        self.emit(Event(int(time()), "operator", "*", 0, 0, 0, "reset", "reset"))

    def begin(self, scope):
        p = self.policy
        identity = self.principal(scope) if self.principal else None
        source = (
            ("user:" + str(identity))
            if identity is not None
            else "peer:" + (scope.get("client") or ("unknown",))[0]
        )
        actor = blake2s(source.encode(), key=self._key, digest_size=12).hexdigest()
        route = scope["path"] if scope["path"] in p.sensitive else "*"
        denied = False if self.denied is None else self.denied(scope)
        if type(denied) is not bool:
            raise TypeError("denied must return a trusted boolean")
        key = (actor, route)
        with self._lock:
            now = self.clock()
            b = self._buckets.get(key)
            if b is None or b.expires <= now:
                if b is None and len(self._buckets) >= p.capacity:
                    self._buckets.popitem(last=False)
                b = self._buckets[key] = Bucket(now + p.window)
            self._buckets.move_to_end(key)
            b.requests += 1
            count = b.requests
            reason = classify(p, count, b.failures, denied)
            retry = (
                math.ceil(b.expires - now)
                if reason in ("rate_limit", "auth_limit")
                else 0
            )
        if self.defense is not None:
            target = self.scope(scope)
            if target is not None:
                try:
                    ticket = self.defense.before(target, enforce=p.mode == "protect")
                except (OSError, sqlite3.Error):
                    logger.error("Paxarc defense store unavailable")
                    if (
                        reason == "normal"
                        and getattr(self.defense, "on_unavailable", "local") == "deny"
                    ):
                        reason, retry = "coordinator_unavailable", 1
                else:
                    b = _ScopedRequest(b, ticket)
                    if reason == "normal":
                        reason, retry = ticket["reason"], ticket["retry"]
        return key, b, count, reason, retry

    def record(self, key, b, count, reason, retry, block, status, *, scope=None):
        """Observe the response once. Optional enrichment cannot affect enforcement."""
        ticket = None
        if isinstance(b, _ScopedRequest):
            ticket, b = b.ticket, b.bucket
        with self._lock:
            if not block and status in (401, 403):
                b.failures += 1
            failed = b.failures
        label = (
            "auth_failure" if reason == "normal" and status in (401, 403) else reason
        )
        action = (
            "block"
            if block
            else (
                "would_block"
                if reason != "normal"
                else ("flag" if label != "normal" else "allow")
            )
        )
        values, logged = {}, {}
        if self.signal_provider is not None:
            try:
                values = self.signal_schema.validate(self.signal_provider(scope))
                logged = self.signal_schema.project(values, "log")
            except Exception:  # noqa: BLE001 — isolate failures in operator callbacks
                values = {}
                logger.error("Paxarc discarded invalid custom signals")
        event = Event(
            int(time()), *key, status, count, failed, label, action, retry, logged
        )
        if ticket is not None:
            try:
                event_id = self.defense.record(
                    ticket,
                    event,
                    window=self.policy.window,
                    enforce=self.policy.mode == "protect",
                )
            except Exception:  # noqa: BLE001 — isolate failures in operator callbacks
                logger.error("Paxarc defense event could not be recorded")
            else:
                if self.on_defense_event is not None:
                    try:
                        self.on_defense_event(
                            event_id, replace(event, signals=logged.copy())
                        )
                    except Exception:  # noqa: BLE001 — isolate failures in operator callbacks
                        logger.error("Paxarc defense event hook failed")
        if self.inbox is not None:
            try:
                self.inbox.submit(event, values, self.signal_schema, self.policy.window)
            except Exception:  # noqa: BLE001 — isolate failures in operator callbacks
                logger.error("Paxarc advisory enqueue failed")
        self.emit(event)


class Middleware:
    def __init__(self, app, guard):
        self.app, self.guard = app, guard

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        g = self.guard
        decision = (
            await asyncio.to_thread(g.begin, scope) if g.offload else g.begin(scope)
        )
        reason, retry = decision[-2:]
        block = reason != "normal" and g.policy.mode == "protect"

        async def record(status):
            if g.offload:
                await asyncio.to_thread(g.record, *decision, block, status, scope=scope)
            else:
                g.record(*decision, block, status, scope=scope)

        if block:
            status = block_status(reason, retry)
            headers = [(b"cache-control", b"no-store")]
            if retry:
                headers.append((b"retry-after", str(retry).encode()))
            await record(status)
            await send(
                {"type": "http.response.start", "status": status, "headers": headers}
            )
            await send({"type": "http.response.body", "body": b""})
            return

        recorded = False

        async def observe(message):
            nonlocal recorded
            if message["type"] == "http.response.start" and not recorded:
                recorded = True
                await record(message["status"])
            await send(message)

        await self.app(scope, receive, observe)


def protect(app, policy=None, **options):
    guard = Guard(policy, **options)
    app.add_middleware(Middleware, guard=guard)
    return guard
