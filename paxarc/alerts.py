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

from .extensions import bind_extensions
from .timeline import Timelines

LOG = logging.getLogger("paxarc")


class Alerts:
    def __init__(
        self,
        service,
        path,
        webhook=None,
        *,
        extra_slots=0,
        timelines=False,
        extensions=None,
    ):
        if not isinstance(timelines, bool):
            raise TypeError("timelines must be a boolean")
        self.timeline = Timelines() if timelines else None
        if not isinstance(service, str) or not re.fullmatch(
            r"[a-zA-Z0-9_.-]{1,80}", service
        ):
            raise ValueError("Use a short service label")
        bind_extensions(extensions, service)
        self.extensions = extensions
        self.service = service
        self.path = path
        self.sent = {}
        self.windows = {}
        self.target = None
        self.slots = threading.BoundedSemaphore(2 + extra_slots)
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

    def visit(
        self,
        path=None,
        *,
        resource=None,
        event="paxarc.visit",
        run=None,
        method=None,
        ref=None,
    ):
        now = time.monotonic()
        end, count = self.windows.get(event, (0, 0))
        if now >= end:
            end, count = now + 60, 0
        if count >= 60:
            return
        self.windows[event] = end, count + 1
        return self.signal(
            event,
            run or uuid4().hex,
            path=path,
            resource=resource,
            method=method,
            ref=ref,
        )

    def _record(
        self,
        event,
        run,
        game=None,
        *,
        path=None,
        resource=None,
        method=None,
        group=None,
        actions=None,
        volume=None,
        moves_count=None,
        elapsed_seconds=None,
    ):
        record = {
            "event": event,
            "at": datetime.now(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
        }
        if resource is not None:
            record["resource"] = resource
        if method is not None:
            record["method"] = method
        if game is not None:
            record["game"] = game
        if moves_count is not None:
            record["moves_count"] = moves_count
        if elapsed_seconds is not None:
            record["elapsed_seconds"] = elapsed_seconds
        if event == "paxarc.permission_probe":
            record.update(
                group=group, actions=actions, count=len(actions), window_seconds=60
            )
        if event == "paxarc.bulk_access":
            record.update(
                group=group, count=volume[0], bytes_sent=volume[1], window_seconds=60
            )
        record.update(service=self.service, id=run)
        if path or self.path:
            record["path"] = path or self.path
        return record

    @staticmethod
    def _log(record):
        data = json.dumps(record)
        LOG.warning("%s", data)
        return data

    def check(self):
        """Operator-only synchronous probe, separate from live delivery limits."""
        record = self._record("paxarc.test", uuid4().hex)
        record["test"] = True
        data = self._log(record)
        return self._deliver(data) if self.target else None

    def signal(self, event, run, game=None, *, ref=None, **fields):
        record = self._record(event, run, game, **fields)
        issued = self.timeline.append(record, ref) if self.timeline else None
        if self.extensions is not None:
            self.extensions._accept(record)
        self._enqueue(event, self._log(record))
        return issued

    def _enqueue(self, event, data):
        now = time.monotonic()
        if self.target is None:
            return
        if event == "paxarc.canary":
            slots = self.priority
        elif event in ("paxarc.permission_probe", "paxarc.bulk_access"):
            # Each monitor already coalesces per group and caps all groups.
            slots = self.slots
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

    def _deliver(self, data):
        url = self.target
        connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=3)
        try:
            path = (url.path or "/") + ("?" + url.query if url.query else "")
            connection.request("POST", path, data, {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                return response.status
        finally:
            connection.close()

    def _post(self, data, slots):
        try:
            if not 200 <= self._deliver(data) < 300:
                LOG.warning("Paxarc webhook rejected alert")
        except (OSError, ValueError, http.client.HTTPException):
            LOG.warning("Paxarc webhook delivery failed")
        finally:
            slots.release()
