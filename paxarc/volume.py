"""Opt-in, content-free observations of completed sensitive reads and exports."""

import hmac
import secrets
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from uuid import uuid4

from .alerts import Alerts
from .detect import _CAPACITY, _ID, _WINDOW


class VolumeMonitor:
    """One monitor per policy. Count successful operations once after completion."""

    def __init__(
        self,
        *,
        service,
        count_limit=10,
        byte_limit=50 * 1024 * 1024,
        webhook=None,
        extensions=None,
    ):
        if type(count_limit) is not int or not 1 <= count_limit <= 10**6:
            raise ValueError("Choose a count limit between 1 and 1,000,000")
        if type(byte_limit) is not int or not 1 <= byte_limit <= 2**50:
            raise ValueError("Choose a byte limit between 1 and 2**50")
        self._count = count_limit
        self._bytes = byte_limit
        self._secret = secrets.token_bytes(32)
        self._alerts = Alerts(service, None, webhook, extensions=extensions)
        self._recent = OrderedDict()
        self._sent = OrderedDict()
        self._lock = threading.Lock()

    def group_id(self, *, workspace, account):
        if all(isinstance(x, str) and _ID.fullmatch(x) for x in (workspace, account)):
            return hmac.digest(
                self._secret, (workspace + "\0" + account).encode("ascii"), "sha256"
            ).hex()[:32]
        return None

    def completed(self, *, workspace, account, bytes_sent):
        """Report only the size. A group may emit one warning every 60 seconds."""
        if type(bytes_sent) is not int or not 0 <= bytes_sent <= 2**50:
            return
        group = self.group_id(workspace=workspace, account=account)
        if group is None:
            return
        with self._lock:
            totals = self._record(group, bytes_sent, time.monotonic())
        if totals:
            with suppress(Exception):
                self._alerts.signal(
                    "paxarc.bulk_access", uuid4().hex, group=group, volume=totals
                )

    def _record(self, group, size, now):
        # Keep the current second and 59 preceding seconds, at most 60 buckets.
        second = int(now)
        while self._sent and next(iter(self._sent.values())) <= now - _WINDOW:
            self._sent.popitem(last=False)
        if group in self._sent:
            return None
        bins = self._recent.pop(group, {})
        bins = {t: r for t, r in bins.items() if t > second - _WINDOW}
        n, b = bins.get(second, (0, 0))
        bins[second] = (n + 1, b + size)
        count = sum(r[0] for r in bins.values())
        total = sum(r[1] for r in bins.values())
        if count >= self._count or total >= self._bytes:
            if len(self._sent) >= 60:
                return None
            self._sent[group] = now
            return count, total
        if len(self._recent) >= _CAPACITY:
            self._recent.popitem(last=False)
        self._recent[group] = bins
        return None
