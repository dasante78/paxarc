"""Opt-in asynchronous Redis coordinator for verified sessions and fictional jobs."""

import asyncio
import hmac
import inspect
import json
import re
import secrets
import time
from contextlib import suppress
from uuid import uuid4

from fastapi import HTTPException, Request

from .alerts import Alerts
from .detect import PermissionMonitor
from .games import UI
from .guard import SessionGuard

_SCRIPT = (UI / "shared.lua").read_text()
_TABLES = (
    "policy",
    "starts",
    "jobs",
    "jobs-exp",
    "pending",
    "pending-exp",
    "active",
    "active-exp",
    "groups",
    "groups-exp",
    "sent",
    "sent-exp",
)


class RedisGuard:
    """Provide a connected redis.asyncio client and the same private key on all workers."""

    def __init__(
        self,
        *,
        redis,
        secret,
        service,
        actions,
        identify,
        threshold=4,
        mode="observe",
        webhook=None,
        extensions=None,
    ):
        if not callable(getattr(redis, "eval", None)):
            raise TypeError("Provide an asynchronous Redis client")
        if not isinstance(secret, str) or not re.fullmatch("[0-9a-f]{64}", secret):
            raise ValueError("Provide a private 32-byte key as lowercase hex")
        if mode not in ("observe", "enforce"):
            raise ValueError("Choose observe or enforce")
        if not callable(identify) or inspect.iscoroutinefunction(identify):
            raise TypeError("Provide a synchronous server identity lookup")
        PermissionMonitor(service=service, actions=actions, threshold=threshold)
        self._alerts = Alerts(service, None, webhook, extensions=extensions)
        self._redis = redis
        self._identify = identify
        self._mode = mode
        self._actions = frozenset(actions)
        self._threshold = str(threshold)
        self._secret = bytes.fromhex(secret)
        self._service = service
        self._policy = self._digest("config", mode, self._threshold, *sorted(actions))
        self._keys = [f"paxarc:1:{{{service}}}:{k}" for k in _TABLES]
        self._warnings = {}

    def _digest(self, *fields):
        return hmac.digest(
            self._secret, "\0".join((self._service, *fields)).encode("ascii"), "sha256"
        ).hex()

    def _identity(self, request):
        with suppress(Exception):
            return SessionGuard._validate(self._identify(request))
        return None

    def group_id(self, *, workspace, account):
        if SessionGuard._validate(
            {"workspace": workspace, "account": account, "client": "group"}
        ):
            return self._digest("group", workspace, account)[:32]
        return None

    def _warn(self, event):
        now = time.monotonic()
        if now >= self._warnings.get(event, 0):
            self._warnings[event] = now + 60
            with suppress(Exception):
                self._alerts.signal("paxarc.contain_" + event, uuid4().hex)

    async def _call(self, op, identity, action="", token="", run=""):
        scope = self._digest("session", *identity) if identity else ""
        group = self._digest("group", *identity[:2])[:32] if identity else ""
        handle = self._digest("job", token) if token else ""
        try:
            async with asyncio.timeout(1):
                raw = await self._redis.eval(
                    _SCRIPT,
                    len(self._keys),
                    *self._keys,
                    op,
                    self._policy,
                    self._mode,
                    self._threshold,
                    scope,
                    group,
                    action,
                    handle,
                    run,
                )
            data = json.loads(raw)
            if data.get("ok") is not True or (
                op in ("check", "release") and type(data.get("active")) is not bool
            ):
                raise ValueError("Invalid coordinator response")
        except Exception:  # noqa: BLE001 - client errors must never grant access
            self._warn("unavailable")
            return None
        with suppress(Exception):
            if "actions" in data:
                self._alerts.signal(
                    "paxarc.permission_probe",
                    uuid4().hex,
                    group=group,
                    actions=data["actions"],
                )
        with suppress(Exception):
            if "event" in data:
                self._alerts.signal("paxarc.contain_" + data["event"], data["match"])
        return data

    async def denied(self, request, action):
        identity = self._identity(request)
        if identity and isinstance(action, str) and action in self._actions:
            await self._call("denied", identity, action)

    async def blocked(self, request):
        identity = self._identity(request)
        if not identity:
            self._warn("unverified")
            return self._mode == "enforce"
        if self._mode == "observe":
            return False
        data = await self._call("check", identity)
        return data is None or data["active"]

    async def protect(self, request: Request):
        if await self.blocked(request):
            raise HTTPException(
                403, "Access denied", headers={"Cache-Control": "no-store"}
            )

    async def release(self, *, workspace, account, client):
        identity = SessionGuard._validate(
            {"workspace": workspace, "account": account, "client": client}
        )
        if not identity:
            raise ValueError("Invalid identity")
        data = await self._call("release", identity)
        if data is None:
            raise RuntimeError("Could not confirm release")
        return data["active"]

    async def _job(self, request, action, alerts, templates, ref):
        identity = self._identity(request)
        if action.startswith("stage-"):
            token = "job_" + secrets.token_hex(16)
            data = await self._call("start", identity, action[6:], token, uuid4().hex)
        else:
            token = request.headers.get("x-recovery-job", "")
            if not re.fullmatch("job_[0-9a-f]{32}", token):
                return {"error": "Job unavailable"}, 404
            data = await self._call(action, identity, token=token)
        if not data:
            return {"error": "Busy"}, 503
        if "job_event" in data:
            with suppress(Exception):
                alerts.signal(
                    "paxarc.job_" + data["job_event"],
                    data["run"],
                    resource=data["name"],
                    ref=ref,
                )
        state = data["state"]
        if state == "complete":
            row = templates[data["name"]]
            return {"state": "complete", "source": row["source"], **row["result"]}, 200
        return {
            "queued": ({"state": "queued", "job": token, "next": "status"}, 202),
            "packing": ({"state": "packing", "next": "status"}, 202),
            "ready": ({"state": "ready", "next": "collect"}, 200),
            "pending": ({"error": "Job pending", "next": "status"}, 409),
            "busy": ({"error": "Busy"}, 429),
            "missing": ({"error": "Job unavailable"}, 404),
        }[state]
