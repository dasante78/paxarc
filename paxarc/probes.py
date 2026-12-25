"""Observe a fixed set of requests without taking ownership of any application route."""

import threading
import time
from contextlib import suppress
from uuid import uuid4

from .alerts import Alerts

WATCHED = {
    b"/.env": "environment",
    b"/.env.local": "environment",
    b"/.env.production": "environment",
    b"/.git/config": "git",
    b"/.git/HEAD": "git",
}


class FileProbeMiddleware:
    """One warning per minute per installation, including when the host returns 200."""

    def __init__(self, app, *, service, webhook, extensions=None, tarpit=None):
        self.app = app
        self.alerts = Alerts(service, None, webhook, extensions=extensions)
        self.tarpit = tarpit
        self.lock = threading.Lock()
        self.next_alert = 0.0

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("GET", "HEAD"):
            path = scope.get("raw_path")
            if path is None:
                path = scope["path"].encode("utf-8")
            resource = WATCHED.get(path)
            if resource:
                # An unavailable log sink must not break the host request.
                with suppress(Exception):
                    self.observe(resource)
                if self.tarpit is not None:
                    await self.tarpit.wait()
        await self.app(scope, receive, send)

    def observe(self, resource):
        with self.lock:
            now = time.monotonic()
            if now < self.next_alert:
                return
            self.next_alert = now + 60
        self.alerts.signal("paxarc.file_probe", uuid4().hex, resource=resource)
