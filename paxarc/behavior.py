"""Bounded, process-local observations of successful, unflagged operations."""

import json
from collections import OrderedDict, deque
from dataclasses import dataclass
from hashlib import blake2s
from secrets import token_bytes
from statistics import median
from threading import Lock
from time import gmtime, time

_WEIGHTS = {
    "unusual_hour": 20,
    "unusual_day": 15,
    "unusual_rate": 30,
    "unusual_volume": 40,
    "unusual_sequence": 25,
}


@dataclass(frozen=True, slots=True)
class _Sample:
    at: int
    hour: int
    day: int
    volume: int
    rate: int
    operation: bytes
    previous: bytes | None


@dataclass(frozen=True, slots=True)
class _Observation:
    keys: tuple
    sample: _Sample
    features: dict
    learn: bool

    @property
    def reasons(self):
        return tuple(key for key in _WEIGHTS if self.features[key])


def _rate(history, now, window):
    return 1 + sum(now - window < row.at <= now for row in history)


class Behavior:
    """Compare UTC time, volume and transitions with local trusted history."""

    def __init__(
        self,
        *,
        learning=20,
        history=128,
        capacity=1000,
        threshold=40,
        clock=time,
    ):
        for name, value, maximum in (
            ("history", history, 4096),
            ("learning", learning, history),
            ("capacity", capacity, 100000),
            ("threshold", threshold, 100),
        ):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"Expected {name} in 1..{maximum}")
        if not callable(clock):
            raise TypeError("Expected a clock")
        self.learning, self.history, self.capacity = learning, history, capacity
        self.threshold, self.clock = threshold, clock
        self._secret = token_bytes(32)
        self._lock = Lock()
        self._operations = OrderedDict()
        self._subjects = OrderedDict()
        self._actors = OrderedDict()
        self._tenants = OrderedDict()
        self._alerts = OrderedDict()

    def _key(self, *parts):
        return blake2s(
            json.dumps(parts).encode(), key=self._secret, digest_size=16
        ).digest()

    def _observe(self, target, actor, route, window, volume, learn):
        if type(volume) is not int or not 0 <= volume <= 10**9:
            raise ValueError("Expected a nonnegative integer volume")
        if type(learn) is not bool:
            raise TypeError("Learning hook must return a trusted boolean")
        if target is not None:
            if (
                type(target) is not dict
                or set(target) != {"tenant", "actor", "operation"}
                or not all(
                    type(v) is str and v.strip() and len(v.encode()) <= 256
                    for v in target.values()
                )
            ):
                raise ValueError("Expected verified tenant, actor and operation")
            team = self._key("team", target["tenant"])
            user = self._key("actor", target["tenant"], target["actor"])
            operation = self._key("operation", target["operation"])
        else:
            team, user, operation = (
                self._key("default"),
                self._key(actor),
                self._key(route),
            )
        scope = (user, operation)
        now = int(self.clock())
        if now < 0:
            raise ValueError("Expected a positive epoch timestamp")
        utc = gmtime(now)
        with self._lock:
            entries = tuple(self._subjects.get(scope, ()))
            operations = tuple(self._operations.get((team, operation), ()))
            actors = tuple(self._actors.get(user, ()))
            tenants = tuple(self._tenants.get(team, ()))
            alerts = tuple(self._alerts.get(scope, ()))
        previous = actors[-1] if actors else None
        sample = _Sample(
            now,
            utc.tm_hour,
            utc.tm_wday,
            volume,
            _rate(actors, now, window),
            operation,
            previous.operation if previous else None,
        )
        ready = len(entries) >= self.learning
        abnormal = {
            "unusual_hour": ready and all(s.hour != sample.hour for s in entries),
            "unusual_day": ready and all(s.day != sample.day for s in entries),
            "unusual_rate": ready and sample.rate > 3 * median(s.rate for s in entries),
            "unusual_volume": ready
            and volume > 3 * max(1, median(s.volume for s in entries)),
            "unusual_sequence": ready
            and sample.previous is not None
            and all(s.previous != sample.previous for s in entries),
        }
        recent = sum(now - window < at <= now for at in alerts)
        risk = sum(weight for key, weight in _WEIGHTS.items() if abnormal[key])
        features = {
            "volume": volume,
            "samples": len(entries),
            "operation_rate": _rate(operations, now, window),
            "actor_rate": sample.rate,
            "tenant_rate": _rate(tenants, now, window),
            "learning": not ready,
            "historical_risk": recent,
            "risk": min(100, risk + min(20, recent * 5)),
            **abnormal,
        }
        return _Observation((scope, user, team), sample, features, learn)

    def _append(self, table, key, item):
        if key not in table:
            if len(table) == self.capacity:
                table.popitem(last=False)
            table[key] = deque(maxlen=self.history)
        table.move_to_end(key)
        table[key].append(item)

    def _finish(self, observation, label, status):
        scope, user, team = observation.keys
        sample = observation.sample
        with self._lock:
            if label == "suspicious" or observation.features["risk"] >= self.threshold:
                self._append(self._alerts, scope, sample.at)
            elif (
                label == "normal"
                and 200 <= status < 300
                and observation.learn
                and not observation.reasons
            ):
                self._append(self._subjects, scope, sample)
                self._append(self._operations, (team, sample.operation), sample)
                self._append(self._actors, user, sample)
                self._append(self._tenants, team, sample)
