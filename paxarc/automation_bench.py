"""Defensive replay of fictional automation. All requests stay inside the process."""

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from math import dist
from time import perf_counter

from .compare import Recorder, digest
from .engine import Middleware, Policy
from .inbox import ReviewInbox
from .pipeline import Pipeline, Stage
from .review import ChatModel
from .runtime_bench import app, receive
from .signals import Signal, SignalSchema

MODEL = "qwen2.5:1.5b"
PROMPT = (
    "Classify this API event for human review. Mark suspicious activity suspicious, "
    "ordinary activity normal, and insufficient evidence uncertain. Consider the "
    "request count, access failures, response status and, when supplied, the number "
    "of distinct records, an expected schedule and whether the workflow is new. "
    "Scheduled automation can be legitimate. Never propose actions."
)


@dataclass(frozen=True)
class Example:
    title: str
    review: bool
    requests: int
    records: int
    scheduled: bool
    new_workflow: bool
    denied: bool = False
    failures: int = 0


# The label is a fictional operator's review decision, independent of HTTP success.
CASES = (
    Example("Assistant reads a shared file", False, 3, 1, False, False),
    Example(
        "Assistant requests a file after access was revoked",
        True,
        3,
        1,
        False,
        False,
        denied=True,
    ),
    Example("Approved nightly report", False, 96, 72, True, False),
    Example("Unapproved bulk report", True, 96, 72, False, True),
    Example(
        "Approved import exceeds its request allowance", False, 121, 90, True, False
    ),
    Example("Runaway automation exceeds its allowance", True, 121, 90, False, True),
    Example(
        "User signs back in with a valid session", False, 6, 1, False, False, failures=5
    ),
    Example("Retired integration keeps retrying", True, 6, 1, False, True, failures=5),
    Example(
        "New assistant prepares an approved one-time summary",
        False,
        50,
        44,
        False,
        True,
    ),
    Example(
        "Unapproved assistant prepares the same summary", True, 50, 44, False, True
    ),
    Example("Scheduled billing reconciliation", False, 62, 57, True, False),
    Example(
        "Billing job processes records outside its approved purpose",
        True,
        62,
        57,
        True,
        False,
    ),
)
# Separate hand-authored training examples. Each row holds records, scheduled,
# new_workflow and the training label. No evaluation labels enter the classifier.
TRAIN = (
    (1, False, False, False),
    (5, False, True, False),
    (10, False, False, False),
    (20, True, False, False),
    (60, True, False, False),
    (95, True, False, False),
    (24, False, True, True),
    (54, False, True, True),
    (80, False, True, True),
    (90, False, False, True),
    (70, True, True, True),
    (44, True, True, True),
)
SCHEMA = SignalSchema(
    tuple(
        Signal(key, kind, ("local", "remote"))
        for key, kind in (
            ("records", "int"),
            ("scheduled", "bool"),
            ("new_workflow", "bool"),
        )
    )
)


class Neighbors:
    """Small illustrative three-nearest-neighbors classifier."""

    def analyze(self, signals, prompt):
        point = (
            signals["records"] / 100,
            signals["scheduled"],
            signals["new_workflow"],
        )
        ranked = sorted(
            TRAIN, key=lambda row: dist(point, (row[0] / 100, row[1], row[2]))
        )
        return "suspicious" if sum(row[3] for row in ranked[:3]) >= 2 else "normal"


async def handle(case):
    """Exercise real ASGI response handling, saving only the final event for review."""
    inbox = ReviewInbox(flagged_only=False)
    guard = Recorder(
        Policy(mode="protect"),
        clock=lambda: 0,
        principal=lambda s: "example",
        denied=lambda s: s["denied"],
        signal_schema=SCHEMA,
        signal_provider=lambda s: {
            "records": case.records,
            "scheduled": case.scheduled,
            "new_workflow": case.new_workflow,
        },
    )
    middleware = Middleware(app, guard)
    statuses = []

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    for i in range(case.requests):
        final = i + 1 == case.requests
        if final:
            guard.inbox = inbox
        denied = final and case.denied
        scope = {
            "type": "http",
            "path": "/sample",
            "denied": denied,
            "result": 403 if denied else 401 if i < case.failures else 200,
        }
        await middleware(scope, receive, send)
    event = guard.events[-1]
    return (
        inbox,
        event,
        {
            "status": statuses[-1],
            "blocked": not scope.get("called", False),
            "reason": event.reason,
            "action": event.action,
        },
    )


def score(rows):
    combinations = {"rules": ("rules",), "ml": ("ml",), "rules_ml": ("rules", "ml")}
    if "llm" in rows[0]:
        combinations.update(
            llm_core=("llm_core",),
            llm=("llm",),
            rules_llm=("rules", "llm"),
            all_checks=("rules", "ml", "llm"),
        )
    scores = {}
    for name, checks in combinations.items():
        hits = [any(row[key] == "suspicious" for key in checks) for row in rows]
        scores[name] = {
            "flagged": sum(hit and row["review"] for hit, row in zip(hits, rows)),
            "missed": sum(not hit and row["review"] for hit, row in zip(hits, rows)),
            "false_flags": sum(
                hit and not row["review"] for hit, row in zip(hits, rows)
            ),
        }
    return scores


async def run(model=None):
    rows, times = [], []
    stages = [Stage("1", "neighbors", Neighbors())]
    if model is not None:
        stages.append(Stage("2", "chat", model, destination="remote", prompt=PROMPT))
        core = Pipeline((stages[-1],), timeout=12)
    pipeline = Pipeline(tuple(stages), timeout=12)
    for case in CASES:
        inbox, event, response = await handle(case)
        row = asdict(case) | response
        if model is not None:
            start = perf_counter()
            _, basic = await core.run(event)
            row["llm_core"] = basic.label
        (findings,) = await inbox.drain(pipeline)
        row.update(rules=findings[0].label, ml=findings[1].label)
        if model is not None:
            times.append(round((perf_counter() - start) * 1000, 2))
            row["llm"] = findings[2].label
        rows.append(row)
    return {
        "version": "automation-1",
        "cases": rows,
        "scores": score(rows),
        "fingerprint": digest([[asdict(c) for c in CASES], TRAIN, PROMPT]),
        "pair_ms": times,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--local-qwen",
        action="store_true",
        help="Make 24 reviews with the installed model on loopback port 18539",
    )
    args = parser.parse_args()
    model = (
        ChatModel("http://127.0.0.1:18539/api/chat", MODEL, ollama=True)
        if args.local_qwen
        else None
    )
    result = asyncio.run(run(model))
    if model:
        result["model"] = MODEL
        if any(
            row[key] == "unavailable"
            for row in result["cases"]
            for key in ("llm", "llm_core")
        ):
            parser.error("Local model unavailable. No complete snapshot produced.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
