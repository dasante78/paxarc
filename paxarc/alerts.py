"""Local alerts plus optional, bounded HTTPS delivery to a trusted operator URL."""

import http.client
import json
import logging
import re
import threading
from datetime import UTC, datetime
from urllib.parse import urlsplit

LOG = logging.getLogger("paxarc")


class Alerts:
    def __init__(self, repo, webhook):
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}(/[a-zA-Z0-9_.-]{1,100})?", repo):
            raise ValueError("Use a short project name or owner/repo")
        self.repo = repo
        self.target = None
        self.slots = threading.BoundedSemaphore(2)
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

    def first_move(self, game):
        data = json.dumps(
            {
                "event": "paxarc.play",
                "repo": self.repo,
                "game": game,
                "at": datetime.now(UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z"),
            }
        )
        LOG.warning("%s", data)
        if not self.target:
            return
        if not self.slots.acquire(blocking=False):
            LOG.warning("Paxarc webhook busy, delivery skipped")
            return
        try:
            threading.Thread(target=self._post, args=(data,), daemon=True).start()
        except RuntimeError:
            self.slots.release()
            LOG.warning("Paxarc webhook unavailable")

    def _post(self, data):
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
            self.slots.release()
