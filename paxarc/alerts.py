"""Local alerts plus optional, bounded HTTPS delivery to a trusted operator URL."""

import http.client
import json
import logging
import re
import threading
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

LOG = logging.getLogger("paxarc")


class Alerts:
    def __init__(self, service, path, webhook=None):
        if not isinstance(service, str) or not re.fullmatch(
            r"[a-zA-Z0-9_.-]{1,80}", service
        ):
            raise ValueError("Use a short service label")
        self.service = service
        self.path = path
        self.sent = {}
        self.window = 0
        self.visits = 0
        self.target = None
        self.slots = threading.BoundedSemaphore(2)
        self.priority = threading.BoundedSemaphore(1)
        if webhook is not None:
            url = urlsplit(webhook)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or url.fragment
                or url.port == 0
            ):
                raise ValueError("Use an HTTPS webhook without credentials or fragment")
            self.target = url

    def visit(self, path=None):
        now = time.monotonic()
        if now >= self.window:
            self.window = now + 60
            self.visits = 0
        if self.visits >= 60:
            return
        self.visits += 1
        self.signal("paxarc.visit", uuid4().hex, path=path)

    def signal(self, event, run, game=None, *, path=None):
        record = {
            "event": event,
            "at": datetime.now(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
        }
        if game is not None:
            record["game"] = game
        record.update(service=self.service, path=path or self.path, id=run)
        data = json.dumps(record)
        LOG.warning("%s", data)
        now = time.monotonic()
        if self.target is None:
            return
        if event == "paxarc.canary":
            slots = self.priority
        else:
            if now < self.sent.get(event, -1):
                return
            self.sent[event] = now + 60
            slots = self.slots
        if not slots.acquire(blocking=False):
            LOG.warning("Paxarc webhook busy, delivery skipped")
            return
        try:
            threading.Thread(target=self._post, args=(data, slots), daemon=True).start()
        except RuntimeError:
            slots.release()
            LOG.warning("Paxarc webhook unavailable")

    def _post(self, data, slots):
        url = self.target
        try:
            connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=3)
            try:
                path = (url.path or "/") + ("?" + url.query if url.query else "")
                connection.request(
                    "POST", path, data, {"Content-Type": "application/json"}
                )
                with connection.getresponse() as response:
                    if not 200 <= response.status < 300:
                        LOG.warning("Paxarc webhook rejected alert")
            finally:
                connection.close()
        except (OSError, ValueError, http.client.HTTPException):
            LOG.warning("Paxarc webhook delivery failed")
        finally:
            slots.release()
