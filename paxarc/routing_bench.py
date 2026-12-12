"""Compare advisory routing on fixed synthetic snapshots, entirely offline."""

import asyncio
import json
from dataclasses import dataclass

from .engine import Event, Policy, classify
from .findings import Finding, summarize
from .pipeline import Pipeline, Stage
from .review import Statistics


@dataclass(frozen=True)
class _Case:
    positive: bool
    requests: int
    failures: int = 0
    denied: bool = False


# Labels represent operator judgments and are never sent to a reviewer.
# Identical counts can describe both routine and unwanted activity.
_CASES = (
    _Case(False, 4),
    _Case(False, 40),
    _Case(False, 84),
    _Case(False, 85),
    _Case(False, 100),
    _Case(False, 121),
    _Case(True, 12, failures=5),
    _Case(True, 1, denied=True),
    _Case(True, 121),
    _Case(True, 85),
    _Case(True, 120),
    _Case(True, 84),
)


def _event(policy, case):
    reason = classify(policy, case.requests, case.failures, case.denied)
    action = "allow" if reason == "normal" else "would_block"
    return Event(
        0,
        "synthetic",
        "*",
        403 if case.denied else 200,
        case.requests,
        case.failures,
        reason,
        action,
    )


class _Stub:
    def __init__(self, *, offline=False):
        self.calls = 0
        self.offline = offline

    def analyze(self, signals, prompt):
        self.calls += 1
        if self.offline:
            raise ConnectionError("simulated outage")
        return "normal"


def _stage(stub):
    return Stage("1.5", "stub", stub, when="flagged")


async def _failure_check(policy, stats):
    event = _event(policy, _Case(True, 1, denied=True))
    stub = _Stub(offline=True)
    pipeline = Pipeline((stats, _stage(stub)))
    findings = await pipeline.run(event, window=policy.window)
    passed = (
        stub.calls == 1
        and event.action == "would_block"
        and findings[0] == Finding("0", "guard", "suspicious", ("ownership",))
        and findings[1].label == "normal"
        and findings[2] == Finding("1.5", "stub", "unavailable", ("review_failed",))
        and summarize(findings) == "suspicious"
    )
    return {
        "passed": passed,
        "model_calls": stub.calls,
        "unavailable": sum(f.label == "unavailable" for f in findings),
        "action": event.action,
    }


async def _run():
    policy = Policy()
    events = [(_event(policy, case), case.positive) for case in _CASES]
    positives = sum(positive for _, positive in events)
    stats = Stage("1", "volume", Statistics())
    stub = _Stub()
    rows = []
    for name, stages in (
        ("Rules", ()),
        ("Rules + statistics", (stats,)),
        ("Rules + statistics + stub", (stats, _stage(stub))),
    ):
        pipeline = Pipeline(stages)
        before = stub.calls
        flagged = false_positives = misses = unavailable = 0
        for event, positive in events:
            findings = await pipeline.run(event, window=policy.window)
            alert = summarize(findings) == "suspicious"
            flagged += alert
            false_positives += alert and not positive
            misses += positive and not alert
            unavailable += sum(f.label == "unavailable" for f in findings)
        rows.append(
            {
                "name": name,
                "flagged": flagged,
                "false_positives": false_positives,
                "misses": misses,
                "model_calls": stub.calls - before,
                "unavailable": unavailable,
            }
        )
    return {
        "cases": len(events),
        "positives": positives,
        "negatives": len(events) - positives,
        "rows": rows,
        "failure_check": await _failure_check(policy, stats),
    }


def suite():
    """Return a repeatable JSON-compatible report with a separate outage probe."""
    return asyncio.run(_run())


if __name__ == "__main__":
    report = suite()
    print(json.dumps(report, indent=2))
    if not report["failure_check"]["passed"] or any(
        row["unavailable"] for row in report["rows"]
    ):
        raise SystemExit(1)
