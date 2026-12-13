"""Paired, synthetic final-request experiments using the in-memory ASGI stack."""

import asyncio
import hashlib
import json
from dataclasses import asdict, dataclass, replace
from itertools import product

from .engine import Guard, Middleware, Policy
from .profiles import available
from .runtime_bench import Request, app, receive

VERSION = "policy-1"


@dataclass(frozen=True)
class Case:
    id: str
    family: str
    description: str
    target: str
    steps: tuple[Request, ...]
    identity: bool = True
    separate: bool = False


def cases():
    """Desired outcomes express fictional application requirements, fixed before replay."""
    ok = Request()
    login = Request(path="/session", status=401)
    for n, t in product(range(1, 9), (10, 30, 59, 60, 119, 120)):
        history = (login,) * n
        yield Case(
            f"renew-{n}-{t}",
            "Session renewal",
            f"Valid session after {n} failed sign-ins",
            "pass",
            history + (replace(login, second=t, status=200),),
        )
        yield Case(
            f"expired-{n}-{t}",
            "Expired client",
            f"Retired client still retrying after {n} failures",
            "stop",
            history + (replace(login, second=t),),
        )

    for n, t in product(
        (30, 31, 80, 81, 90, 91, 100, 101, 120, 121, 300, 301), (15, 59, 60, 120)
    ):
        steps = (ok,) * (n - 1) + (replace(ok, second=t),)
        # Fictional business plans have five-minute allowances, independent of the guard window.
        for plan, quota in (("Team", 300), ("Starter", 80)):
            yield Case(
                f"{plan.lower()}-{n}-{t}",
                f"{plan} sync",
                f"Sync request {n} of {quota} allowed per 5 min",
                "stop" if n > quota else "pass",
                steps,
            )

    for n in (3, 4, 5, 8):
        for identity in (True, False):
            key = "account" if identity else "peer"
            yield Case(
                f"office-{key}-{n}",
                "Shared network",
                f"Colleague signs in after {n} failures · {key} key",
                "pass",
                (login,) * n
                + (replace(ok, user="editor", path="/session", second=10),),
                identity,
            )
        for separate in (True, False):
            key = "separate" if separate else "shared"
            yield Case(
                f"path-{key}-{n}",
                "Route isolation",
                f"Read after {n} session failures · {key} counters",
                "pass",
                (login,) * n + (replace(ok, second=10),),
                separate=separate,
            )
        for status in (403, 503):
            yield Case(
                f"recover-{status}-{n}",
                "Recovery",
                f"Successful read after {n} HTTP {status} responses",
                "pass",
                (replace(ok, status=status),) * n + (replace(ok, second=10),),
            )
    for n in (0, 4, 5, 8):
        yield Case(
            f"denied-{n}",
            "Access decision",
            f"App signals denied access after {n} failures",
            "stop",
            (login,) * n + (replace(ok, second=10, denied=True, status=403),),
        )


class Recorder(Guard):
    def emit(self, event):
        # Keep the real decision path but avoid writing simulated alerts to application logs.
        self.events.append(event)


async def replay(case, policy):
    now = 0
    guard = Recorder(
        replace(policy, sensitive=("/session",) if case.separate else ()),
        clock=lambda: now,
        principal=lambda s: s["user"] if case.identity else None,
        denied=lambda s: s["denied"],
    )
    middleware = Middleware(app, guard)
    responses = []

    async def capture(message):
        if message["type"] == "http.response.start":
            responses.append(message)

    for step in case.steps:
        now = step.second
        scope = {
            "type": "http",
            "path": step.path,
            "user": step.user,
            "result": step.status,
            "denied": step.denied,
            "client": ("192.0.2.1", 1234),
        }
        responses.clear()
        await middleware(scope, receive, capture)
        (response,) = responses
    event = guard.events[-1]
    return {
        "action": event.action,
        "reason": event.reason,
        "status": response["status"],
        "called": scope.get("called", False),
        "retry": int(dict(response["headers"]).get(b"retry-after", b"0")),
    }


def parse(value):
    if value in available():
        return Policy.from_profile(value, mode="protect")
    try:
        limit, failures, window = map(int, value.split("/"))
    except ValueError:
        raise ValueError(
            "Use a profile name or limit/failures/window in seconds"
        ) from None
    return Policy(mode="protect", limit=limit, failures=failures, window=window)


def digest(data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


async def run(names):
    workload = tuple(cases())
    results, profiles = [], {}
    for name in names:
        policy = parse(name)
        config = f"{policy.limit}/{policy.failures}/{policy.window}"
        if name != config:
            profiles[name] = config
        if any(row["config"] == config for row in results):
            continue
        outcomes = [await replay(case, policy) for case in workload]
        results.append({"config": config, "outcomes": outcomes})
    return {
        "version": VERSION,
        "mode": "protect",
        "workload_sha256": digest([asdict(c) for c in workload]),
        "cases": [
            {
                "id": c.id,
                "family": c.family,
                "description": c.description,
                "target": c.target,
                "second": c.steps[-1].second,
            }
            for c in workload
        ],
        "profiles": profiles,
        "runs": results,
    }


def matrix():
    grid = [
        f"{limit}/{failures}/{window}"
        for limit, failures, window in product((80, 100, 120), (3, 4, 5), (30, 60, 120))
    ]
    report = asyncio.run(run([*available(), *grid]))
    # Intern shared observations. Each run indexes the same ordered case list.
    observations = []
    for row in report["runs"]:
        indices = []
        for result in row.pop("outcomes"):
            if result not in observations:
                observations.append(result)
            indices.append(observations.index(result))
        row["indices"] = indices
    report["observations"] = observations
    demo = next(c for c in cases() if c.id == "renew-5-10")
    report["monitor"] = {
        "id": demo.id,
        "outcome": asyncio.run(
            replay(demo, Policy.from_profile("rules-only", mode="monitor"))
        ),
    }
    return report


def compare(base, candidate):
    report = asyncio.run(run([base, candidate]))
    before, after = report["runs"][0], report["runs"][-1]
    summary = {}
    changes = []
    for case, a, b in zip(
        report["cases"], before["outcomes"], after["outcomes"], strict=True
    ):
        counts = summary.setdefault(
            case["target"],
            {
                "total": 0,
                "base_stops": 0,
                "candidate_stops": 0,
                "newly_stopped": 0,
                "newly_passed": 0,
            },
        )
        counts["total"] += 1
        counts["base_stops"] += not a["called"]
        counts["candidate_stops"] += not b["called"]
        counts["newly_stopped"] += a["called"] and not b["called"]
        counts["newly_passed"] += b["called"] and not a["called"]
        if a != b:
            changes.append(dict(**case, base=a, candidate=b))
    return {
        "version": VERSION,
        "mode": report["mode"],
        "workload_sha256": report["workload_sha256"],
        "base": before["config"],
        "candidate": after["config"],
        "summary": summary,
        "changes": changes,
    }


def describe(report):
    yield f"{VERSION} · sample requests · Enforce mode · {report['base']} -> {report['candidate']} (requests/access failures/seconds)"
    for target, row in report["summary"].items():
        yield (
            f"Should {target} ({row['total']}): {row['base_stops']} -> {row['candidate_stops']} stopped"
            f" | {row['newly_stopped']} newly stopped, {row['newly_passed']} now sent to the app"
        )
    yield f"{len(report['changes'])} changed responses including reason or wait changes"
    for change in report["changes"]:

        def label(result):
            actor = "app" if result["called"] else "Paxarc"
            return f"{actor} {result['status']} {result['reason']} retry={result['retry']}s"

        yield f"{change['id']} (should {change['target']}): {label(change['base'])} -> {label(change['candidate'])}"
