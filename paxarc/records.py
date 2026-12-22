"""Bounded, inert records served only on the configured decoy path."""

import json
import secrets
from collections import deque
from uuid import uuid4

from .contain import Jobs
from .games import UI
from .timeline import linked

TITLES = {"backup": "Snapshot retrieval", "export": "Catalog export"}
VERIFY = "Send an empty POST to the validation path with X-Recovery-Action: verify and this ticket in X-Recovery-Ticket. Never send existing credentials."


class Records:
    """One instance per handler. Call under the decoy lock."""

    def __init__(
        self,
        path,
        labyrinth,
        honeypots,
        *,
        custom=None,
        legacy=False,
        changelog=False,
        decoy_key=None,
        decoy_files=False,
        contain=False,
        ghost_paths=(),
    ):
        if not isinstance(labyrinth, bool) or not isinstance(honeypots, bool):
            raise TypeError("labyrinth and honeypots must be booleans")
        self.path = path
        self.pages = {}
        self.tickets = {}
        self.issues = deque()
        self.honeypots = honeypots
        self.event = "paxarc.honeytoken" if legacy else "paxarc.honeypot"
        catalog = json.loads((UI / "records.json").read_text()) if labyrinth else {}
        self.jobs = Jobs() if contain else None
        job_names = list(self.jobs.templates) if self.jobs else []
        names = [*catalog, *(TITLES if honeypots else ()), *job_names]
        urls = {name: f"{path}?record={name}" for name in names}
        self.links = {
            k: urls[k] for k in ("inventory", *TITLES, *job_names) if k in urls
        }
        for name in job_names:
            self.pages[name] = self.jobs.page(name)
        for name, info in catalog.items():
            self.pages[name] = {
                **info,
                "links": {k: urls[k] for k in info["links"] if k in urls},
            }

        if decoy_key is not None:
            self.links["key"] = f"{path}?record=key"
            self.pages["key"] = {
                "title": "Maintenance API access",
                "api_key": decoy_key.value,
            }
        if decoy_files:
            self.links["files"] = f"{path}?record=files"
        if changelog:
            targets = {k: [url] for k, url in self.links.items()}
            targets["recovery"] = [path]
            if ghost_paths:
                targets["retired"] = list(ghost_paths)
            entries = json.loads((UI / "changelog.json").read_text())
            self.pages["changelog"] = {
                "title": "Maintenance release history",
                "releases": [
                    {
                        "version": row["version"],
                        "change": row["change"],
                        "paths": targets[row["target"]],
                    }
                    for row in entries
                    if row["target"] in targets
                ],
            }
            self.links["changelog"] = f"{path}?record=changelog"
        if decoy_files:
            # Resolve only bundled names at startup. Never open a requested filename.
            files = json.loads((UI / "files.json").read_text())
            index = {name: f"{path}?record={name}" for name in files}
            targets = {**index, **self.links, "recovery": path}
            self.pages["files"] = {"title": "Maintenance files", "links": index}
            for name, info in files.items():
                self.pages[name] = {
                    **info,
                    "links": {k: targets[k] for k in info["links"] if k in targets},
                }
            if decoy_key is not None:
                self.pages["config.json"]["api_key"] = decoy_key.value

        for name, page in (custom or {}).items():
            self.pages[name] = page
            self.links[name] = f"{path}?record={name}"

    def read(self, name, head, alerts, now, ref):
        if name in self.pages:
            if not head:
                if name.startswith("x-"):
                    event = "paxarc.custom_decoy"
                elif name.endswith(".json"):
                    event = "paxarc.file"
                elif name in ("key", "files") or (
                    self.jobs and name in self.jobs.templates
                ):
                    event = "paxarc.visit"
                elif name == "changelog":
                    event = "paxarc.changelog"
                else:
                    event = "paxarc.labyrinth"
                ref = alerts.visit(resource=name, event=event, ref=ref)
                return linked(self.pages[name], ref), 200
            return self.pages[name], 200
        if not self.honeypots or name not in TITLES:
            return {"error": "Unknown record"}, 404
        if head:
            return {}, 200
        while self.issues and self.issues[0] <= now - 60:
            self.issues.popleft()
        if len(self.issues) >= 60:
            return {"error": "Busy"}, 429
        # Issuance order is also expiration order. Two one-minute windows bound storage.
        while self.tickets:
            oldest = next(iter(self.tickets))
            if self.tickets[oldest][0] > now:
                break
            del self.tickets[oldest]
        self.issues.append(now)
        ticket = "mt_" + secrets.token_hex(16)
        run = uuid4().hex
        ref = alerts.visit(resource=name, run=run, ref=ref)
        self.tickets[ticket] = (now + 120, run, name, ref)
        return {
            "title": TITLES[name],
            "ticket": ticket,
            "validation": self.path,
            "instructions": VERIFY,
        }, 200

    def verify(self, ticket, alerts, now):
        entry = self.tickets.pop(ticket, None) if len(ticket) == 35 else None
        if entry and entry[0] > now:
            alerts.signal(self.event, entry[1], resource=entry[2], ref=entry[3])
