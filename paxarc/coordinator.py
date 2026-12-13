"""Optional private coordination for trusted application workers.

Only two authenticated operations are exposed. The operator opens the backing
Defense on the coordinator host to approve, reject or undo a change.
"""

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import ssl
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from time import time
from urllib.parse import urlsplit

from .adaptive import Defense, _name
from .engine import Event

_ATTEMPT = "/v1/attempt"
_OUTCOME = "/v1/outcome"
_BODY_LIMIT = 4096
_SKEW = 30
_TOKEN = re.compile("[0-9a-f]{32}")
_DIGEST = re.compile("[0-9a-f]{64}")
_ADDRESS = re.compile("[a-zA-Z0-9.-]+")
_LOCAL = {"127.0.0.1", "::1"}
_DECISIONS = {"normal", "adaptive_block", "operation_limit", "tenant_limit"}
_REASONS = _DECISIONS | {
    "live_block",
    "live_throttle",
    "live_flag",
    "live_unavailable",
    "live_shadow",
    "rate_limit",
    "auth_limit",
    "ownership",
    "auth_failure",
}
_ACTIONS = {"allow", "flag", "block", "would_block"}


def _key(value):
    if type(value) is not bytes or not 32 <= len(value) <= 128:
        raise ValueError("Supply a 32–128 byte secret from trusted configuration")
    return value


def _tag(key, purpose, text):
    return hmac.new(key, purpose + b"\0" + text, hashlib.sha256).hexdigest()


def _encode(value):
    return json.dumps(
        value, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()


def _uint(value, low=0, high=2**63 - 1):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Unexpected numeric value")
    return value


def _identity(key, kind, value):
    if type(value) is not str or not value.strip() or len(value.encode()) > 256:
        raise ValueError("Expected a trusted identity of 1–256 bytes")
    return _tag(key, kind, value.encode())


def scope_ids(key, tenant, actor=None):
    """Resolve local operator IDs when editing remote clients' scoped limits."""
    _key(key)
    identities = {"tenant": _identity(key, b"tenant", tenant)}
    if actor is not None:
        identities["actor"] = _identity(key, b"actor", actor)
    return identities


def _origin(value):
    if (
        type(value) is not str
        or not value.isascii()
        or any(ord(c) <= 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid coordinator origin")
    parts = urlsplit(value)
    host = parts.hostname
    authority = "[::1]" if host == "::1" else host
    if authority and parts.port is not None:
        authority += f":{parts.port}"
    if (
        not host
        or parts.netloc.lower() != authority
        or not (_ADDRESS.fullmatch(host) or host == "::1")
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or "?" in value
        or "#" in value
        or parts.port == 0
        or (parts.scheme != "https" and not (parts.scheme == "http" and host in _LOCAL))
    ):
        raise ValueError("Use an HTTPS origin or exact local loopback HTTP origin")
    return parts


def _wire(key, path, now, nonce, payload):
    return _tag(key, b"request", f"{path}\n{now}\n{nonce}\n".encode() + payload)


class RemoteDefense:
    """A synchronous, authenticated client for the Guard's defense option.

    ASGI middleware offloads calls to a thread. Requests are not retried.
    """

    offload = True

    def __init__(self, origin, *, key, timeout=0.25, on_unavailable="deny"):
        if type(on_unavailable) is not str or on_unavailable not in ("deny", "local"):
            raise ValueError("Expected deny or local on unavailability")
        self.on_unavailable = on_unavailable
        if type(timeout) not in (int, float) or not 0 < timeout <= 5:
            raise ValueError("Use a positive timeout no greater than 5 seconds")
        self._origin = _origin(origin)
        self._key = _key(key)
        self._timeout = timeout
        self._context = (
            ssl.create_default_context() if self._origin.scheme == "https" else None
        )

    def _post(self, path, data):
        origin = self._origin
        nonce = secrets.token_hex(16)
        issued = int(time())
        payload = _encode(data)
        signature = _wire(self._key, path, issued, nonce, payload)
        headers = {
            "Content-Type": "application/json",
            "X-Paxarc-Time": str(issued),
            "X-Paxarc-Nonce": nonce,
            "X-Paxarc-Signature": signature,
        }
        if self._context is None:
            connection = HTTPConnection(
                origin.hostname, origin.port, timeout=self._timeout
            )
        else:
            connection = HTTPSConnection(
                origin.hostname,
                origin.port,
                timeout=self._timeout,
                context=self._context,
            )
        try:
            connection.request("POST", path, body=payload, headers=headers)
            response = connection.getresponse()
            raw = response.read(_BODY_LIMIT + 1)
            expected = _tag(self._key, b"response", nonce.encode() + raw)
            received = response.getheader("X-Paxarc-Signature", "")
            if (
                response.status != 200
                or len(raw) > _BODY_LIMIT
                or not hmac.compare_digest(received, expected)
            ):
                raise OSError("Coordinator request failed")
            result = json.loads(raw)
            if type(result) is not dict:
                raise ValueError("Unexpected coordinator response")
            return result
        except (OSError, HTTPException, ValueError, TypeError):
            raise OSError("Coordinator unavailable or invalid reply") from None
        finally:
            connection.close()

    def before(self, scope, *, enforce):
        if (
            type(scope) is not dict
            or set(scope) != {"tenant", "actor", "operation"}
            or scope["actor"] is None
        ):
            raise ValueError("Expected tenant, actor and operation")
        if type(enforce) is not bool:
            raise TypeError("Expected a boolean enforcement flag")
        data = scope_ids(self._key, scope["tenant"], scope["actor"])
        data.update(operation=_name(scope["operation"]), enforce=enforce)
        result = self._post(_ATTEMPT, data)
        try:
            if (
                set(result) != {"token", "reason", "retry"}
                or not _TOKEN.fullmatch(result["token"])
                or result["reason"] not in _DECISIONS
                or (result["reason"] != "normal")
                != bool(_uint(result["retry"], 0, 3600))
            ):
                raise ValueError("Invalid ticket")
        except (TypeError, ValueError):
            raise OSError("Invalid coordinator response") from None
        return result

    def record(self, ticket, event, *, window, enforce):
        # Do not forward actor, route, headers, request data or custom fields.
        data = {
            "token": ticket["token"],
            "status": event.status,
            "requests": event.requests,
            "failures": event.failures,
            "reason": event.reason,
            "action": event.action,
            "retry": event.retry,
            "window": window,
        }
        _check_event(data)
        return _uint(self._post(_OUTCOME, data).get("id"), 1)


def _check_event(data):
    if (
        set(data)
        != {
            "token",
            "status",
            "requests",
            "failures",
            "reason",
            "action",
            "retry",
            "window",
        }
        or not _TOKEN.fullmatch(data["token"])
        or data["reason"] not in _REASONS
        or data["action"] not in _ACTIONS
    ):
        raise ValueError("Invalid outcome")
    _uint(data["status"], 100, 599)
    _uint(data["requests"], 1)
    _uint(data["failures"])
    _uint(data["retry"], 0, 3600)
    _uint(data["window"], 1, 3600)


def _trusted_transport(scope):
    if scope.get("scheme") == "https":
        return True
    remote, local = scope.get("client"), scope.get("server")
    return bool(
        scope.get("scheme") == "http"
        and remote
        and local
        and remote[0] in _LOCAL
        and local[0] in _LOCAL
    )


class Coordinator:
    """Dedicated ASGI app. Host only inside a trusted worker network."""

    def __init__(self, defense, *, key):
        if not isinstance(defense, Defense):
            raise TypeError("Coordinator requires a local Defense store")
        self._defense = defense
        self._key = _key(key)
        with defense._transaction() as (db, _):
            db.execute("""CREATE TABLE IF NOT EXISTS receipts(
                token TEXT PRIMARY KEY, expires INTEGER, ticket TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS receipt_age ON receipts(expires)")

    def _process(self, path, nonce, issued, raw):
        # Reserve a nonce and consume any reply ticket before recording a response.
        # No in-memory map needs to be synchronized between ASGI workers.
        data = json.loads(raw)
        if type(data) is not dict:
            raise ValueError("Expected JSON object")
        if path == _ATTEMPT:
            if (
                set(data) != {"tenant", "actor", "operation", "enforce"}
                or not _DIGEST.fullmatch(data["tenant"])
                or not _DIGEST.fullmatch(data["actor"])
                or type(data["enforce"]) is not bool
            ):
                raise ValueError("Invalid attempt")
            _name(data["operation"])
        else:
            _check_event(data)
        with self._defense._transaction() as (db, _):
            now = int(time())
            if abs(now - issued) > _SKEW:
                raise ValueError("Expired request")
            db.execute("DELETE FROM receipts WHERE expires<=?", (now,))
            added = db.execute(
                "INSERT OR IGNORE INTO receipts VALUES(?,?,NULL)",
                ("n:" + nonce, issued + _SKEW + 1),
            ).rowcount
            if not added:
                raise ValueError("Duplicate message")
            if path == _OUTCOME:
                token = data.pop("token")
                row = db.execute(
                    "SELECT ticket FROM receipts WHERE token=?", (token,)
                ).fetchone()
                if not row:
                    raise ValueError("Unrecognized or consumed ticket")
                db.execute("DELETE FROM receipts WHERE token=?", (token,))
                ticket = json.loads(row[0])
        if path == _ATTEMPT:
            enforce = data.pop("enforce")
            ticket = self._defense.before(data, enforce=enforce)
            token = secrets.token_hex(16)
            with self._defense._transaction() as (db, _):
                db.execute(
                    "INSERT INTO receipts VALUES(?,?,?)",
                    (
                        token,
                        now + min(300, self._defense.retention),
                        json.dumps(ticket),
                    ),
                )
            return {
                "token": token,
                "reason": ticket["reason"],
                "retry": ticket["retry"],
            }
        window = data.pop("window")
        event = Event(timestamp=now, actor="", route="*", **data)
        return {
            "id": self._defense.record(
                ticket, event, window=window, enforce=ticket["enforce"]
            )
        }

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                else:
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return

        async def finish(status, payload=b"", signature=None):
            headers = [
                (b"cache-control", b"no-store"),
                (b"content-type", b"application/json"),
            ]
            if signature:
                headers.append((b"x-paxarc-signature", signature.encode()))
            await send(
                {"type": "http.response.start", "status": status, "headers": headers}
            )
            await send({"type": "http.response.body", "body": payload})

        path = scope["path"]
        if (
            not _trusted_transport(scope)
            or scope["method"] != "POST"
            or path not in (_ATTEMPT, _OUTCOME)
            or scope.get("query_string")
        ):
            return await finish(404)
        headers = {k.lower(): v for k, v in scope["headers"]}
        try:
            issued = int(headers[b"x-paxarc-time"])
            nonce = headers[b"x-paxarc-nonce"].decode("ascii")
            signature = headers[b"x-paxarc-signature"].decode("ascii")
            if (
                not _TOKEN.fullmatch(nonce)
                or not _DIGEST.fullmatch(signature)
                or abs(int(time()) - issued) > _SKEW
                or headers[b"content-type"] != b"application/json"
            ):
                raise ValueError
        except (ValueError, KeyError):
            return await finish(401)
        raw = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            block = message.get("body", b"")
            if len(raw) + len(block) > _BODY_LIMIT:
                return await finish(413)
            raw.extend(block)
            if not message.get("more_body"):
                break
        if not hmac.compare_digest(
            signature, _wire(self._key, path, issued, nonce, raw)
        ):
            return await finish(401)
        try:
            result = await asyncio.to_thread(self._process, path, nonce, issued, raw)
        except (TypeError, ValueError, RecursionError):
            return await finish(400)
        except (sqlite3.Error, OSError):
            return await finish(503)
        payload = _encode(result)
        await finish(
            200, payload, _tag(self._key, b"response", nonce.encode() + payload)
        )
