import json
import logging
import math
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass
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


@dataclass
class Bucket:
    expires: float
    requests: int = 0
    failures: int = 0


def classify(policy, count, failed, denied):
    if denied:
        return "ownership"
    if failed >= policy.failures:
        return "auth_limit"
    if count > policy.limit:
        return "rate_limit"
    return "normal"


class Guard:
    """Fixed windows per principal and configured path, bounded to one process."""

    def __init__(
        self, policy=None, *, clock=monotonic, sink=None, principal=None, denied=None
    ):
        self.policy = policy or Policy()
        self.clock, self.sink, self.principal, self.denied = (
            clock,
            sink,
            principal,
            denied,
        )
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
                self.sink(event)
            except Exception:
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
            reason = classify(p, b.requests, b.failures, denied)
            retry = (
                math.ceil(b.expires - now)
                if reason in ("rate_limit", "auth_limit")
                else 0
            )
            return key, b, b.requests, reason, retry


class Middleware:
    def __init__(self, app, guard):
        self.app, self.guard = app, guard

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        g = self.guard
        key, b, count, reason, retry = g.begin(scope)
        block = reason != "normal" and g.policy.mode == "protect"

        def record(status):
            with g._lock:
                if not block and status in (401, 403):
                    b.failures += 1
                failed = b.failures
            label = reason
            if reason == "normal" and status in (401, 403):
                label = "auth_failure"
            action = (
                "block"
                if block
                else (
                    "would_block"
                    if reason != "normal"
                    else ("flag" if label != "normal" else "allow")
                )
            )
            g.emit(
                Event(int(time()), *key, status, count, failed, label, action, retry)
            )

        if block:
            status = 429 if retry else 403
            headers = [(b"cache-control", b"no-store")]
            if retry:
                headers.append((b"retry-after", str(retry).encode()))
            record(status)
            await send(
                {"type": "http.response.start", "status": status, "headers": headers}
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def observe(message):
            if message["type"] == "http.response.start":
                record(message["status"])
            await send(message)

        await self.app(scope, receive, observe)


def protect(app, policy=None, **options):
    guard = Guard(policy, **options)
    app.add_middleware(Middleware, guard=guard)
    return guard
