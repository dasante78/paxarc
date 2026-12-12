"""Bounded provider comparison on the same 12 synthetic snapshots as routing_bench."""

import argparse
import asyncio
import json
import math
import statistics
from collections import Counter
from hashlib import sha256
from time import perf_counter

from .decision import DecisionModel, GeminiDecisionModel
from .engine import Policy
from .pipeline import Pipeline, Stage
from .review import ChatModel, Statistics
from .routing_bench import _CASES, _event

PROMPT = (
    "Classify one API activity snapshot for human review. Repeated failed sign-ins, "
    "access denials and high request volume can indicate suspicious activity. "
    "Mark ordinary activity normal. Choose uncertain for insufficient evidence. "
    "The window is in seconds. Do not propose an action."
)


def _metrics(labels, truth):
    flagged = [label == "suspicious" for label in labels]
    return {
        "detected": sum(hit and positive for hit, positive in zip(flagged, truth)),
        "misses": sum(not hit and positive for hit, positive in zip(flagged, truth)),
        "false_flags": sum(
            hit and not positive for hit, positive in zip(flagged, truth)
        ),
        "uncertain": labels.count("uncertain"),
        "unavailable": labels.count("unavailable"),
    }


async def compare(model, *, name, layer="2", repeats=1, call_limit=12, timeout=10):
    if type(repeats) is not int or not 1 <= repeats <= 5:
        raise ValueError("Choose 1 to 5 passes")
    count = len(_CASES) * repeats
    if type(call_limit) is not int or not count <= call_limit <= 60:
        raise ValueError("Budget must cover the full comparison and cannot exceed 60")
    pipeline = Pipeline(
        (Stage(layer, "candidate", model, destination="remote", prompt=PROMPT),),
        max_calls=1,
        timeout=timeout,
    )
    policy = Policy()
    rows = {key: [] for key in ("rules", "rules_stats", "model", "rules_model")}
    truth, timings, failures = [], [], Counter()
    stats = Statistics()
    for case in _CASES * repeats:
        event = _event(policy, case)
        truth.append(case.positive)
        start = perf_counter()
        guard, finding = await pipeline.run(event, window=policy.window)
        timings.append((perf_counter() - start) * 1000)
        rows["rules"].append(guard.label)
        rows["rules_stats"].append(
            "suspicious"
            if guard.label == "suspicious"
            else stats.analyze({"requests": event.requests}, "")
        )
        rows["model"].append(finding.label)
        rows["rules_model"].append(
            "suspicious" if guard.label == "suspicious" else finding.label
        )
        if finding.label == "unavailable":
            failures.update(finding.evidence)
    return {
        "version": 1,
        "model": name,
        "cases": len(_CASES),
        "repeats": repeats,
        "positives": sum(truth),
        "negatives": len(truth) - sum(truth),
        "prompt_sha256": sha256(PROMPT.encode()).hexdigest(),
        "attempts": count,
        "failure_reasons": dict(failures),
        "latency_ms": {
            "first": round(timings[0], 2),
            "median": round(statistics.median(timings), 2),
            "p95": round(sorted(timings)[math.ceil(count * 0.95) - 1], 2),
        },
        "rows": {key: _metrics(labels, truth) for key, labels in rows.items()},
        "labels": rows["model"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider", choices=("ollama", "jev", "gemini"), required=True
    )
    parser.add_argument("--model", default="qwen2.5:1.5b")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--call-limit", type=int, required=True)
    parser.add_argument("--allow-hosted", action="store_true")
    args = parser.parse_args()
    if args.provider == "ollama":
        if (
            not 1 <= args.port <= 65535
            or not args.model
            or "cloud" in args.model.lower()
            or "/" in args.model
        ):
            parser.error("Choose a locally installed model and a valid port")
        model = ChatModel(
            f"http://127.0.0.1:{args.port}/api/chat", args.model, ollama=True
        )
        name, layer = args.model, "2"
    else:
        if not args.allow_hosted:
            parser.error(
                "Hosted inference requires --allow-hosted and may incur charges"
            )
        model = DecisionModel() if args.provider == "jev" else GeminiDecisionModel()
        name, layer = (
            ("jev-latest" if args.provider == "jev" else "gemini-decision-1"),
            "1.5",
        )
    try:
        report = asyncio.run(
            compare(
                model,
                name=name,
                layer=layer,
                repeats=args.repeats,
                call_limit=args.call_limit,
            )
        )
    except ValueError as error:
        parser.error(str(error))
    report["provider"] = args.provider
    print(json.dumps(report, indent=2))
    if report["failure_reasons"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
