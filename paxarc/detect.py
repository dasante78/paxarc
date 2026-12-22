"""Report patterns in explicit application denials. No request interception."""

import hmac
import re
import secrets
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from uuid import uuid4

from .alerts import Alerts

_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_ACTION = re.compile(r"[a-z][a-z0-9_.-]{0,47}")
_WINDOW = 60
_CAPACITY = 1024


class PermissionMonitor:
    """Create once per service at startup. Call denied only after authorization."""

    def __init__(self, *, service, actions, threshold=4, webhook=None, extensions=None):
        if (
            not isinstance(actions, (list, tuple))
            or not 2 <= len(actions) <= 32
            or not all(isinstance(a, str) and _ACTION.fullmatch(a) for a in actions)
            or len(set(actions)) != len(actions)
        ):
            raise ValueError("Choose 2–32 distinct, fixed action labels")
        if type(threshold) is not int or not 2 <= threshold <= len(actions):
            raise ValueError("Threshold must be between 2 and the number of actions")
        self._actions = frozenset(actions)
        self._threshold = threshold
        self._alerts = Alerts(service, None, webhook, extensions=extensions)
        self._secret = secrets.token_bytes(32)
        self._recent = OrderedDict()
        self._cooldowns = OrderedDict()
        self._lock = threading.Lock()

    def group_id(self, *, workspace, account):
        """A local correlation label, scoped to this monitor's lifetime."""
        if not all(
            isinstance(s, str) and _ID.fullmatch(s) for s in (workspace, account)
        ):
            return None
        pair = (workspace + "\0" + account).encode("ascii")
        return hmac.digest(self._secret, pair, "sha256").hex()[:32]

    def denied(self, *, workspace, account, action):
        if (
            not isinstance(action, str)
            or len(action) > 48
            or action not in self._actions
        ):
            return
        group = self.group_id(workspace=workspace, account=account)
        if group is None:
            return
        with self._lock:
            labels = self._observe(group, action, time.monotonic())
        if labels:
            # The host must still return its denial if a log sink fails.
            with suppress(Exception):
                self._alerts.signal(
                    "paxarc.permission_probe",
                    uuid4().hex,
                    group=group,
                    actions=labels,
                )

    def _observe(self, group, action, now):
        cutoff = now - _WINDOW
        # Both maps are ordered by last update. Prune lazily, without timers.
        while self._cooldowns and next(iter(self._cooldowns.values())) <= cutoff:
            self._cooldowns.popitem(last=False)
        while self._recent and next(iter(self._recent.values()))[0] <= cutoff:
            self._recent.popitem(last=False)
        if group in self._cooldowns:
            return
        _, previous = self._recent.pop(group, (now, {}))
        seen = {label: at for label, at in previous.items() if at > cutoff}
        seen[action] = now
        if len(seen) >= self._threshold and len(self._cooldowns) < 60:
            self._cooldowns[group] = now
            return sorted(seen)
        if len(self._recent) >= _CAPACITY:
            self._recent.popitem(last=False)
        self._recent[group] = (now, seen)
