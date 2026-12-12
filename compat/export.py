"""Export the in-memory PaxBench ASGI scenarios for other runtimes."""

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import asdict
from itertools import groupby
from pathlib import Path

from paxarc import runtime_bench as bench
from paxarc.engine import Guard, Middleware, Policy

FIXTURE = Path(__file__).with_name("cases.json")
POLICY = {"limit": 120, "failures": 5, "window": 60, "sensitive": ("/billing",)}
COUNTS = ("requests", "failures")


def encode_run(request, results):
    """Only compress runs that expand exactly to the observed responses."""
    first = results[0]
    second = results[1] if len(results) > 1 else first
    increment = {k: second[k] - first[k] for k in COUNTS}
    for i, result in enumerate(results):
        counts = {k: first[k] + i * increment[k] for k in COUNTS}
        if result != first | counts:
            raise ValueError("Split this run before exporting variable responses")
    return {
        "repeat": len(results),
        "request": asdict(request),
        "expect": first,
        "increment": increment,
    }


async def replay_case(name, mode, requests, final_reason):
    guard = Guard(
        Policy(mode=mode, **POLICY),
        clock=lambda: now,
        principal=lambda scope: scope["user"],
        denied=lambda scope: scope["denied"],
    )
    middleware = Middleware(bench.app, guard)
    responses = []

    async def capture(message):
        if message["type"] == "http.response.start":
            responses.append(message)

    steps = []
    index = 0
    for request, run in groupby(requests):
        results = []
        for req in run:
            index += 1
            now = req.second
            scope = {
                "type": "http",
                "path": req.path,
                "user": req.user,
                "result": req.status,
                "denied": req.denied,
            }
            responses.clear()
            await middleware(scope, bench.receive, capture)
            (response,) = responses
            event = guard.events[-1]
            actual = {
                "action": event.action,
                "reason": event.reason,
                "status": response["status"],
                "called": scope.get("called", False),
                "retry": int(dict(response["headers"]).get(b"retry-after", b"0")),
            }
            reason = "auth_failure" if req == bench.failed else "normal"
            if index == len(requests):
                reason = final_reason
            if (
                actual != bench.expected(req, mode, reason)
                or event.status != actual["status"]
                or len(guard.events) != index
            ):
                raise ValueError(f"PaxBench mismatch in {name}, {mode}, step {index}")
            results.append(
                actual | {"requests": event.requests, "failures": event.failures}
            )
        steps.append(encode_run(request, results))
    return {"name": name, "mode": mode, "steps": steps}


async def export():
    cases = [
        await replay_case(name, mode, requests, reason)
        for name, (requests, reason) in bench.scenarios.items()
        for mode in ("monitor", "alert", "protect")
    ]
    return {"version": 1, "policy": POLICY, "cases": cases}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail on fixture drift")
    args = parser.parse_args(argv)
    data = json.dumps(asyncio.run(export()), indent=2) + "\n"
    if args.check:
        if not FIXTURE.is_file() or FIXTURE.read_text(encoding="utf-8") != data:
            print(
                "Missing or stale cases.json. Run python -m compat.export",
                file=sys.stderr,
            )
            return 1
    else:
        FIXTURE.write_text(data, encoding="utf-8")
    return 0


if __name__ == "__main__":
    logging.getLogger("paxarc").setLevel(logging.ERROR)
    raise SystemExit(main())
