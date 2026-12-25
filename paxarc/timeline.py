"""Short-lived decoy link history. A shared link is not an identity."""

import re
import secrets
import time
from collections import deque
from uuid import uuid4


class Timelines:
    """Use under the per-handler lock. Never store request data or tell a client the log ID."""

    def __init__(self):
        self.trails = {}

    def append(self, record, ref):
        now = time.monotonic()
        while self.trails:
            oldest = next(iter(self.trails))
            if self.trails[oldest]["expires"] > now:
                break
            del self.trails[oldest]
        if ref not in self.trails:
            if len(self.trails) >= 256:
                del self.trails[next(iter(self.trails))]
            ref = secrets.token_hex(16)
            self.trails[ref] = {
                "id": uuid4().hex,
                "expires": now + 600,
                "total": 0,
                "steps": deque(maxlen=8),
            }
        trail = self.trails[ref]
        trail["total"] += 1
        trail["steps"].append(
            {
                key: record[key]
                for key in ("at", "event", "path", "method", "resource", "game")
                if key in record
            }
        )
        record["timeline"] = {
            "id": trail["id"],
            "total": trail["total"],
            "steps": list(trail["steps"]),
        }
        return ref


def split_ref(query):
    """Accept one exact trailing reference on a decoy link only."""
    if len(query) <= 68:
        match = re.fullmatch(
            rb"(?:(record=(?:[a-z]+(?:\.json)?|\.env|tree\.[0-9]{2}\.[0-9a-f]{12}|x-[a-z][a-z0-9-]{0,19}))&)?ref=([0-9a-f]{32})",
            query,
        )
        if match:
            return match[1] or b"", match[2].decode("ascii")
    return query, None


def linked(data, ref):
    if not ref:
        return data

    def tag(path):
        return path + ("&" if "?" in path else "?") + "ref=" + ref

    # Copy only the outgoing links. The installed templates are shared.
    result = data.copy()
    if "recovery" in data:
        result["recovery"] = tag(data["recovery"])
    if "links" in data:
        result["links"] = {key: tag(path) for key, path in data["links"].items()}
    if "releases" in data:
        result["releases"] = [
            {**row, "paths": [tag(path) for path in row["paths"]]}
            for row in data["releases"]
        ]
    return result
