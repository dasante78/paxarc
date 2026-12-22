"""Optional process-local restriction on explicitly guarded, authenticated actions."""

import hmac
import inspect
import secrets
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from uuid import uuid4

from fastapi import HTTPException, Request

from .alerts import Alerts
from .detect import _ID, PermissionMonitor


class SessionGuard:
    """Join verified job activity and denials without trusting link or request IDs."""

    def __init__(
        self,
        *,
        service,
        actions,
        identify,
        mode="observe",
        threshold=4,
        webhook=None,
        extensions=None,
    ):
        if mode not in ("observe", "enforce"):
            raise ValueError("Choose observe or enforce")
        if not callable(identify) or inspect.iscoroutinefunction(identify):
            raise TypeError("Provide a synchronous server identity lookup")
        self.monitor = PermissionMonitor(
            service=service,
            actions=actions,
            threshold=threshold,
            webhook=webhook,
            extensions=extensions,
        )
        self._actions = frozenset(actions)
        self._threshold = threshold
        self._identify = identify
        self._enforce = mode == "enforce"
        self._alerts = Alerts(service, None, webhook, extensions=extensions)
        self._secret = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._pending = OrderedDict()
        self._active = OrderedDict()
        self._missing_until = 0

    def _identity(self, request):
        with suppress(Exception):
            scope = self._identify(request)
            return self._validate(scope)
        return None

    @staticmethod
    def _validate(scope):
        if not isinstance(scope, dict):
            return None
        values = tuple(scope.get(k) for k in ("workspace", "account", "client"))
        if all(isinstance(x, str) and _ID.fullmatch(x) for x in values):
            return values
        return None

    def _key(self, identity):
        if identity:
            data = "\0".join(identity).encode("ascii")
            return hmac.digest(self._secret, data, "sha256")

    def _job_owner(self, request):
        return self._key(self._identity(request))

    def denied(self, request, action):
        """Report an existing host denial. Never report a guard-generated denial."""
        identity = self._identity(request)
        if not identity or not isinstance(action, str) or action not in self._actions:
            return
        workspace, account, _ = identity
        self.monitor.denied(workspace=workspace, account=account, action=action)
        self._observe(self._key(identity), action=action)

    def _emit(self, event, job_id):
        # The log ID links to the collection. No job handle or identity leaves here.
        with suppress(Exception):
            self._alerts.signal("paxarc.contain_" + event, job_id)

    def _prune(self, now):
        for store in (self._pending, self._active):
            while store and next(iter(store.values()))["until"] <= now:
                store.popitem(last=False)

    def _observe(self, key, *, action=None, job_id=None):
        if not key:
            return
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if key in self._active:
                return
            old = self._pending.pop(key, {})
            seen = {a: t for a, t in old.get("seen", {}).items() if t > now - 60}
            if action:
                seen[action] = now
            if job_id:
                collected = now
            else:
                collected = old.get("collected")
                if collected is not None and collected > now - 60:
                    job_id = old["job"]
            if not job_id or len(seen) < self._threshold:
                if len(self._pending) >= 1024:
                    self._pending.popitem(last=False)
                self._pending[key] = {
                    "until": now + 60,
                    "seen": seen,
                    "collected": collected,
                    "job": job_id,
                }
                return
            if len(self._active) >= 512:
                event = "capacity"
            else:
                self._active[key] = {
                    "until": now + 300,
                    "job": job_id,
                    "reported": False,
                }
                event = "start" if self._enforce else "observe"
        self._emit(event, job_id)

    def blocked(self, request):
        """An additional veto for authenticated operations. Never grants access."""
        key = self._job_owner(request)
        if not key:
            with self._lock:
                now = time.monotonic()
                if now < self._missing_until:
                    return self._enforce
                self._missing_until = now + 60
            self._emit("unverified", uuid4().hex)
            return self._enforce
        if not self._enforce:
            return False
        with self._lock:
            self._prune(time.monotonic())
            entry = self._active.get(key)
            if not entry:
                return False
            if entry["reported"]:
                return True
            entry["reported"] = True
        self._emit("block", entry["job"])
        return True

    async def protect(self, request: Request):
        """FastAPI dependency for a private route or router after authentication."""
        if self.blocked(request):
            raise HTTPException(
                403, "Access denied", headers={"Cache-Control": "no-store"}
            )

    def release(self, *, workspace, account, client):
        """Trusted operator action. Also forget pending signals."""
        key = self._key(
            self._validate(
                {"workspace": workspace, "account": account, "client": client}
            )
        )
        if not key:
            raise ValueError("Invalid identity")
        with self._lock:
            self._prune(time.monotonic())
            self._pending.pop(key, None)
            entry = self._active.pop(key, None)
        if entry:
            self._emit("release", entry["job"])
        return bool(entry)
