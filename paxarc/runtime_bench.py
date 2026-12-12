"""PaxBench runtime scenarios. Execute real ASGI middleware entirely in memory."""

import asyncio
import platform
import sys
from dataclasses import dataclass, replace
from math import ceil
from time import perf_counter_ns

from .engine import Guard, Middleware, Policy


@dataclass(frozen=True)
class Request:
    path: str = "/documents"
    user: str = "reader"
    status: int = 200
    second: int = 0
    denied: bool = False


# Test vectors are deliberately independent of the engine's classification function.
normal = Request()
failed = replace(normal, status=401)
burst = [normal] * 120
scenarios = {
    "Ordinary request": ([normal], "normal"),
    "At the request limit": (burst, "normal"),
    "Over the request limit": (burst + [replace(normal, second=12)], "rate_limit"),
    "Fifth sign-in failure": ([failed] * 5, "auth_failure"),
    "After five failures": ([failed] * 5 + [replace(normal, second=10)], "auth_limit"),
    "Ownership denied": ([replace(normal, denied=True, status=403)], "ownership"),
    "Window expires": (burst + [replace(normal, second=60)], "normal"),
    "Different account": (burst + [replace(normal, user="editor")], "normal"),
    "Separate route": (burst + [replace(normal, path="/billing")], "normal"),
}


async def receive():
    return {"type": "http.request", "body": b""}


async def send(message):
    pass


async def app(scope, receive, send):
    scope["called"] = True
    await send(
        {"type": "http.response.start", "status": scope["result"], "headers": []}
    )
    await send({"type": "http.response.body", "body": b""})


def expected(req, mode, reason):
    matched = reason in ("ownership", "auth_limit", "rate_limit")
    block = matched and mode == "protect"
    action = "flag" if reason == "auth_failure" else "allow"
    if matched:
        action = "block" if block else "would_block"
    retry = 60 - req.second if block and reason != "ownership" else 0
    return dict(
        reason=reason,
        action=action,
        called=not block,
        status=(429 if retry else 403) if block else req.status,
        retry=retry,
    )


async def replay():
    traces = []
    for name, (steps, reason) in scenarios.items():
        for mode in ("monitor", "alert", "protect"):
            guard = Guard(
                Policy(
                    mode=mode, limit=120, failures=5, window=60, sensitive=("/billing",)
                ),
                clock=lambda: now,
                principal=lambda s: s["user"],
                denied=lambda s: s["denied"],
            )
            middleware = Middleware(app, guard)
            responses = []

            async def capture(message):
                if message["type"] == "http.response.start":
                    responses.append(message)

            passed = True
            for index, req in enumerate(steps):
                now = req.second
                scope = {
                    "type": "http",
                    "path": req.path,
                    "user": req.user,
                    "result": req.status,
                    "denied": req.denied,
                }
                responses.clear()
                await middleware(scope, receive, capture)
                (response,) = responses
                event = guard.events[-1]
                actual = dict(
                    reason=event.reason,
                    action=event.action,
                    called=scope.get("called", False),
                    status=response["status"],
                    retry=int(dict(response["headers"]).get(b"retry-after", b"0")),
                )
                target = (
                    reason
                    if index == len(steps) - 1
                    else ("auth_failure" if req == failed else "normal")
                )
                passed &= (
                    actual == expected(req, mode, target)
                    and event.status == response["status"]
                    and len(guard.events) == index + 1
                )
            traces.append(
                dict(
                    name=name,
                    mode=mode,
                    steps=len(steps),
                    second=req.second,
                    path=req.path,
                    requests=event.requests,
                    failures=event.failures,
                    passed=passed,
                    **actual,
                )
            )
    return traces


async def timing(samples=5000):
    """Interleave timed calls with a matched, unguarded ASGI stub."""
    scope = {"type": "http", "client": ("synthetic", 0), "path": "/", "result": 200}
    targets = {"bare": app}
    for mode in ("monitor", "protect"):
        targets[mode] = Middleware(app, Guard(Policy(mode=mode, limit=100000)))
    times = {name: [] for name in targets}
    items = list(targets.items())
    for i in range(samples + 250):
        # Rotate order to reduce cache/order bias. Exclude scope creation.
        for name, handler in items:
            request = scope.copy()
            start = perf_counter_ns()
            await handler(request, receive, send)
            elapsed = perf_counter_ns() - start
            if not request.get("called"):
                raise RuntimeError("Expected an allowed request")
            if i >= 250:
                times[name].append(elapsed)
        items.append(items.pop(0))

    def quantiles(values):
        values = sorted(values)
        return {
            f"p{q}": round(values[ceil(q * len(values) / 100) - 1] / 1000, 3)
            for q in (50, 95, 99)
        }

    return dict(
        samples=samples,
        unit="us",
        python=sys.version.split()[0],
        system=platform.system(),
        arch=platform.machine(),
        results={name: quantiles(values) for name, values in times.items()},
    )


def execute(include_timing=False):
    async def collect():
        out = {"traces": await replay()}
        if include_timing:
            out["timing"] = await timing()
        return out

    return asyncio.run(collect())
