import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

from .bench import suite
from .engine import Event, Policy
from .profiles import available, profile
from .review import ChatModel, review


def main():
    parser = argparse.ArgumentParser(prog="paxarc")
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser(
        "init", help="Start a local demo with saved limits"
    ).add_argument("--profile", choices=available(), default="rules-only")
    commands.add_parser(
        "analyze", help="List API routes and declared access requirements"
    ).add_argument("spec", type=Path)
    commands.add_parser(
        "profiles", help="List starter setting IDs or show one by ID"
    ).add_argument("name", nargs="?", choices=available())
    bench = commands.add_parser("bench", help="Run the benchmark checks")
    bench.add_argument(
        "--check", action="store_true", help="Fail on benchmark regressions"
    )
    bench.add_argument(
        "--timing", action="store_true", help="Measure in-memory ASGI latency"
    )
    dash = commands.add_parser(
        "dashboard", help="Serve a private local dashboard, or print legacy demo events"
    )
    dash.add_argument("--port", type=int, default=0)
    dash.add_argument("--home")
    dash.add_argument("--terminal", action="store_true")
    commands.add_parser("demo", help="Run the local sign-in example").add_argument(
        "--protect",
        action="store_true",
        help="Enforce rules instead of previewing them",
    )
    r = commands.add_parser("review", help="Review saved events after the response")
    r.add_argument("profile", choices=available())
    r.add_argument(
        "--limit", type=int, default=10, choices=range(1, 101), metavar="1..100"
    )
    comparison = commands.add_parser(
        "compare", help="Compare two sets of limits on sample requests"
    )
    for flag in ("base", "candidate"):
        comparison.add_argument(
            "--" + flag, help="Profile name or requests/failures/seconds"
        )
    comparison.add_argument(
        "--json", action="store_true", help="Print structured changes"
    )
    comparison.add_argument(
        "--matrix",
        action="store_true",
        help="Export the full configuration grid as JSON",
    )
    from . import operations

    operations.register(commands)
    args = parser.parse_args()
    if args.cmd == "dashboard" and not args.terminal:
        from .settings import state_dir

        if (
            args.home
            or (state_dir() / "settings.json").exists()
            or not Path(".paxarc/events.jsonl").exists()
        ):
            return operations.run(args, parser)
    if getattr(args, "operator", False):
        return operations.run(args, parser)

    def show(obj):
        print(json.dumps(obj, indent=2))

    if args.cmd == "compare":
        from .compare import compare, describe, matrix

        if args.matrix:
            if args.base is not None or args.candidate is not None:
                parser.error("--matrix cannot be combined with a policy selection")
            return show(matrix())
        try:
            report = compare(
                "rules-only" if args.base is None else args.base,
                "fastapi-saas" if args.candidate is None else args.candidate,
            )
        except ValueError as exc:
            parser.error(str(exc))
        if args.json:
            return show(report)
        for line in describe(report):
            print(line)
        return
    if args.cmd == "bench":
        import logging

        # Keep simulated alerts out of application logs.
        logger = logging.getLogger("paxarc")
        previous = logger.disabled
        try:
            logger.disabled = True
            report = suite(args.timing)
        finally:
            logger.disabled = previous
        show(report)
        if args.check and report["regressions"]:
            parser.exit(1, "\n".join(report["regressions"]) + "\n")
        return
    if args.cmd == "profiles":
        return show(profile(args.name) if args.name else available())
    root = Path(".paxarc")
    root.mkdir(mode=0o700, exist_ok=True)
    log = root / "events.jsonl"
    if args.cmd == "init":
        try:
            with (root / "config.json").open("x") as out:
                json.dump({"profile": args.profile, "mode": "monitor"}, out, indent=2)
        except FileExistsError:
            parser.error("Existing config left unchanged")
        print("Created .paxarc/config.json")
    elif args.cmd == "analyze":
        spec = json.loads(args.spec.read_text())
        routes = [
            {
                "path": path,
                "method": method.upper(),
                "security": bool(op.get("security", spec.get("security"))),
            }
            for path, methods in spec["paths"].items()
            for method, op in methods.items()
            if method
            in {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
        ]
        (root / "routes.json").write_text(
            json.dumps(
                {"version": spec.get("info", {}).get("version"), "routes": routes},
                indent=2,
            )
        )
        print(f"Indexed {len(routes)} operations in .paxarc/routes.json")
    elif args.cmd == "demo":
        import uvicorn
        from fastapi import FastAPI

        from .engine import protect

        app = FastAPI()

        def save(e):
            with log.open("a") as f:
                print(json.dumps(asdict(e)), file=f)

        config = root / "config.json"
        options = json.loads(config.read_text()) if config.exists() else {}
        mode = "protect" if args.protect else options.get("mode", "monitor")
        guard = protect(
            app,
            # Keep the event viewer available when /private reaches its limit.
            Policy.from_profile(
                options.get("profile", "rules-only"), mode=mode, sensitive=("/private",)
            ),
            sink=save,
        )

        @app.get("/")
        def home():
            return {
                "mode": mode,
                "recent": [asdict(e) for e in list(guard.events)[-10:]],
            }

        @app.get("/private", status_code=401)
        def private():
            return {"detail": "Demo sign-in required"}

        uvicorn.run(app, host="127.0.0.1", port=8040, proxy_headers=False)
    else:
        if not log.exists():
            parser.error("Run paxarc demo and visit it first")
        from collections import deque

        with log.open() as f:
            events = [Event(**json.loads(line)) for line in deque(f, maxlen=1000)]
        if args.cmd == "dashboard":
            from collections import Counter

            show(
                {
                    "recent": len(events),
                    "actions": dict(Counter(e.action for e in events)),
                    "latest": [asdict(e) for e in events[-10:]],
                }
            )
            return

        def model(prefix):
            url = os.getenv(prefix + "_URL")
            if url:
                return ChatModel(
                    url,
                    os.environ[prefix + "_MODEL"],
                    ollama=url.endswith("/api/chat"),
                    token=os.getenv(prefix + "_TOKEN"),
                )

        p = profile(args.profile)
        for e in [
            e
            for e in events
            if e.reason != "reset"
            and (p["review"] == "statistics" or e.reason != "normal")
        ][-args.limit :]:
            show(
                {
                    "at": e.timestamp,
                    "reason": e.reason,
                    "advisory": review(
                        e, p, fast=model("PAX_FAST"), reasoning=model("PAX_DEEP")
                    ),
                }
            )


if __name__ == "__main__":
    main()
