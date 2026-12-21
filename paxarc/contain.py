"""Fictional jobs. Only the decoy owns state. Call under its lock."""

import json
import secrets
from collections import deque
from uuid import uuid4

from .games import UI


class Jobs:
    def __init__(self):
        self.templates = json.loads((UI / "jobs.json").read_text())
        self.starts = deque()
        self.pending = {}

    def page(self, name):
        row = self.templates[name]
        return {
            "title": row["title"],
            "source": row["source"],
            "action": "stage-" + name,
            "instructions": "Send an empty POST here with the action in X-Recovery-Action. For each next action, also send the issued job in X-Recovery-Job. Never send credentials.",
        }

    def start(self, name, alerts, now, ref, owner):
        while self.starts and self.starts[0] <= now - 60:
            self.starts.popleft()
        if len(self.starts) >= 60:
            return {"error": "Busy"}, 429
        while self.pending:
            key = next(iter(self.pending))
            if self.pending[key]["expires"] > now:
                break
            del self.pending[key]
        self.starts.append(now)
        token = "job_" + secrets.token_hex(16)
        run = uuid4().hex
        ref = alerts.signal("paxarc.job_start", run, resource=name, ref=ref)
        self.pending[token] = {
            "expires": now + 120,
            "name": name,
            "run": run,
            "ref": ref,
            "polls": 0,
            "owner": owner,
        }
        return {"job": token, "state": "queued", "next": "status"}, 202

    def advance(self, token, action, alerts, now, owner, guard):
        job = self.pending.get(token)
        if not job or job["expires"] <= now:
            self.pending.pop(token, None)
            return {"error": "Job unavailable"}, 404
        name = job["name"]
        if action == "collect":
            if job["polls"] < 2:
                return {"error": "Job pending", "next": "status"}, 409
            del self.pending[token]
            alerts.signal(
                "paxarc.job_collect", job["run"], resource=name, ref=job["ref"]
            )
            if guard and owner and owner == job["owner"]:
                guard._observe(owner, job_id=job["run"])
            row = self.templates[name]
            return {"state": "complete", "source": row["source"], **row["result"]}, 200
        if job["polls"] < 2:
            job["polls"] += 1
            event = "paxarc.job_progress" if job["polls"] == 1 else "paxarc.job_ready"
            job["ref"] = alerts.signal(event, job["run"], resource=name, ref=job["ref"])
        if job["polls"] == 1:
            return {"state": "packing", "next": "status"}, 202
        return {"state": "ready", "next": "collect"}, 200
