"""Inert inventory markers. Only observe keys the host has already rejected."""

import hmac
import re
import secrets
import threading
import time
from contextlib import suppress
from uuid import uuid4

from .alerts import Alerts


class DecoyKey:
    """Create once at startup, one instance per independent placement."""

    def __init__(
        self,
        *,
        service,
        placement="maintenance",
        webhook=None,
        extensions=None,
        seed=None,
    ):
        if not isinstance(placement, str) or not re.fullmatch(
            r"[a-zA-Z0-9_-]{1,32}", placement
        ):
            raise ValueError("Use a short placement label")
        if seed is None:
            seed = secrets.token_hex(32)
        if not isinstance(seed, str) or not re.fullmatch("[0-9a-f]{64}", seed):
            raise ValueError("Use a dedicated 32-byte seed in lowercase hex")
        self._alerts = Alerts(service, None, webhook, extensions=extensions)
        self._placement = placement
        context = f"paxarc:inventory:v1:{service}:{placement}".encode("ascii")
        self._value = "mtk_" + hmac.digest(bytes.fromhex(seed), context, "sha256").hex()
        self._lock = threading.Lock()
        self._next_alert = 0.0

    @property
    def value(self):
        """Only for fictional inventory. Never register this with a key issuer."""
        return self._value

    def observe_rejected(self, candidate):
        """No return value or authorization decision. Never retain the candidate."""
        if (
            not isinstance(candidate, str)
            or len(candidate) != len(self._value)
            or not candidate.isascii()
            or not hmac.compare_digest(self._value, candidate)
        ):
            return
        with self._lock:
            now = time.monotonic()
            if now < self._next_alert:
                return
            self._next_alert = now + 60
        # A logging failure must never replace the application's rejection.
        with suppress(Exception):
            self._alerts.signal(
                "paxarc.decoy_key", uuid4().hex, resource=self._placement
            )
