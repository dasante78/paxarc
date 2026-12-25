"""Bounded, inert records served only on the configured decoy path."""

import hashlib
import json
import re
import secrets
from collections import deque
from uuid import uuid4

from .contain import Jobs
from .games import UI
from .timeline import linked

TITLES = {"backup": "Snapshot retrieval", "export": "Catalog export"}
VERIFY = "Send an empty POST to the validation path with X-Recovery-Action: verify and this ticket in X-Recovery-Ticket. Never send existing credentials."
TREE_MAX_DEPTH = 12
_TREE_NODE = re.compile(r"tree\.(0[1-9]|1[0-2])\.([0-9a-f]{12})")


def _tree_page(path, name):
    if name == "tree":
        depth, node_id = 0, "root"
    else:
        match = _TREE_NODE.fullmatch(name)
        if not match:
            return None
        depth, node_id = int(match[1]), f"{match[1]}:{match[2]}"
    digest = hashlib.sha256(f"paxarc:tree:v1:{node_id}".encode("ascii")).hexdigest()
    virtual_path = (
        "/git/objects" if depth == 0 else f"/git/objects/{digest[:2]}/{digest[2:10]}"
    )
    entries = [f"pack-{digest[10:18]}.idx", f"manifest-{digest[18:26]}.json"]
    if depth < TREE_MAX_DEPTH:
        links = {}
        for index in range(3):
            child = hashlib.sha256(
                f"paxarc:tree:v1:{node_id}:{index}".encode("ascii")
            ).hexdigest()[:12]
            links[f"{child[:2]}/{child[2:10]}"] = (
                f"{path}?record=tree.{depth + 1:02d}.{child}"
            )
    else:
        links = {"root": f"{path}?record=tree"}
    return {
        "title": "Object directory",
        "virtual_path": virtual_path,
        "depth": depth,
        "max_depth": TREE_MAX_DEPTH,
        "entries": entries,
        "links": links,
    }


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
        decoy_env=False,
        recursive_tree=False,
        dungeon=False,
        contain=False,
        ghost_paths=(),
    ):
        if not isinstance(labyrinth, bool) or not isinstance(honeypots, bool):
            raise TypeError("labyrinth and honeypots must be booleans")
        if not isinstance(decoy_env, bool) or not isinstance(recursive_tree, bool):
            raise TypeError("decoy_env and recursive_tree must be booleans")
        if not isinstance(dungeon, bool):
            raise TypeError("dungeon must be a boolean")
        self.path = path
        self.pages = {}
        self.tickets = {}
        self.issues = deque()
        self.honeypots = honeypots
        self.recursive_tree = recursive_tree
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

        if recursive_tree:
            self.links["tree"] = f"{path}?record=tree"
        if dungeon:
            self.links["dungeon"] = f"{path}?record=dungeon"
        if decoy_key is not None:
            self.links["key"] = f"{path}?record=key"
            self.pages["key"] = {
                "title": "Maintenance API access",
                "api_key": decoy_key.value,
            }
        if decoy_files:
            self.links["files"] = f"{path}?record=files"
        if decoy_env:
            self.links["env"] = f"{path}?record=.env"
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
            if dungeon:
                self.pages["files"]["links"]["dungeon"] = f"{path}?record=dungeon"
        if decoy_env:
            env_data = {
                "PAXARC_ENV": "maintenance",
                "CLUSTER_NAME": "cobalt",
                "STORAGE_REGION": "west",
                "ARCHIVE_MODE": "sealed",
            }
            cred_data = {
                "service": "maintenance-worker",
                "cluster": "cobalt",
                "auth_header": "X-API-Key",
            }
            if decoy_key is not None:
                env_data["MAINTENANCE_API_KEY"] = decoy_key.value
                cred_data["api_key"] = decoy_key.value
            env_links = {"credentials.json": f"{path}?record=credentials.json"}
            cred_links = {".env": f"{path}?record=.env"}
            if decoy_files:
                self.pages["files"]["links"][".env"] = f"{path}?record=.env"
                self.pages["files"]["links"]["credentials.json"] = (
                    f"{path}?record=credentials.json"
                )
                env_links["config.json"] = f"{path}?record=config.json"
                cred_links["config.json"] = f"{path}?record=config.json"
            self.pages[".env"] = {
                "title": "Maintenance environment",
                "format": "dotenv",
                "content": "\n".join(f"{k}={v}" for k, v in env_data.items()),
                "data": env_data,
                "links": env_links,
            }
            cred_page = {
                "title": "Service credentials",
                "data": cred_data,
                "links": cred_links,
            }
            if decoy_key is not None:
                cred_page["api_key"] = decoy_key.value
            self.pages["credentials.json"] = cred_page

        for name, page in (custom or {}).items():
            self.pages[name] = page
            self.links[name] = f"{path}?record={name}"

    def read(self, name, head, alerts, now, ref):
        if name in self.pages:
            if not head:
                if name.startswith("x-"):
                    event = "paxarc.custom_decoy"
                elif name.endswith(".json") or name == ".env":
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
        if self.recursive_tree and (name == "tree" or name.startswith("tree.")):
            page = _tree_page(self.path, name)
            if page is not None:
                if not head:
                    ref = alerts.visit(resource=name, event="paxarc.labyrinth", ref=ref)
                    return linked(page, ref), 200
                return page, 200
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
