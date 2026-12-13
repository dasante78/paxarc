"""Operate an existing local defense database. No implicit provider calls."""

import asyncio
import json
import os
import sqlite3
import time

from .adaptive import Defense
from .investigation import (
    dashboard,
    make_pipeline,
    markdown,
    notify,
    review_events,
    snapshot,
)
from .profiles import available
from .providers import PROVIDERS, create_reviewer
from .settings import Settings, state_dir


def register(commands):
    def add(name, help):
        command = commands.add_parser(name, help=help)
        command.set_defaults(operator=True)
        command.add_argument(
            "--home", help="Private workspace (default PAXARC_HOME or .paxarc)"
        )
        return command

    setup = add("setup", "Create application settings and a private defense database")
    setup.add_argument("--interactive", action="store_true")
    setup.add_argument(
        "--mode", choices=("monitor", "alert", "protect"), default="monitor"
    )
    setup.add_argument("--profile", choices=available(), default="rules-only")
    setup.add_argument(
        "--defense", choices=("observe", "approval", "auto"), default="approval"
    )
    setup.add_argument(
        "--threshold",
        type=int,
        default=10,
        help="Successful operations per scope and window",
    )
    setup.add_argument("--window", type=int, default=60)
    setup.add_argument("--ttl", type=int, default=120)
    setup.add_argument("--retention", type=int, default=86400)
    setup.add_argument("--provider", choices=PROVIDERS, default="statistics")
    setup.add_argument("--model")
    setup.add_argument("--allow-hosted", action="store_true")
    setup.add_argument("--calls", type=int, default=10)
    setup.add_argument("--max-tokens", type=int, default=256)
    setup.add_argument("--timeout", type=float, default=8)
    setup.add_argument("--budget", type=int, default=0)
    setup.add_argument("--cost-per-call", type=int, default=0)
    setup.add_argument("--inline", choices=("off", "shadow", "enforce"), default="off")
    setup.add_argument("--latency-ms", type=int, default=200)
    for field in ("action", "fallback"):
        setup.add_argument(
            "--" + field, choices=("flag", "allow", "block", "throttle"), default="flag"
        )
    doctor = add("doctor", "Check local settings, provider configuration and storage")
    doctor.add_argument(
        "--connect",
        action="store_true",
        help="Send one synthetic test to the configured reviewer",
    )
    supervisor = add(
        "supervise", "Review recent windows with a resumable background worker"
    )
    supervisor.add_argument("--once", action="store_true")
    supervisor.add_argument("--propose", action="store_true")
    supervisor.add_argument("--interval", type=float, default=5)
    supervisor.add_argument("--limit", type=int, default=10)
    supervisor.add_argument(
        "--renew-seconds",
        type=int,
        help="Explicitly renew worker call and cost allowance at this interval",
    )
    supervisor.add_argument("--webhook", action="store_true")
    add("analyses", "Show private model explanations and evidence").add_argument(
        "--limit", type=int, default=20
    )
    add("storage", "Inspect storage or set the database ceiling").add_argument(
        "--max-mb", type=int
    )
    undo = add("undo-limit", "Undo the latest retained change to a specific cap")
    undo.add_argument("id", type=int)
    undo.add_argument("--version", type=int, required=True)
    starter = add(
        "suggest",
        "Generate local starter limits for operator review without applying changes",
    )
    starter.add_argument("--limit", type=int, default=1000)
    add("status", "Display saved protection settings and counters")
    add("rules", "List shared operation limits")
    for cmd in ("logs", "incidents", "history"):
        sub = add(cmd, "Inspect recent " + cmd)
        sub.add_argument("--limit", type=int, default=20)
        if cmd == "logs":
            sub.add_argument(
                "--follow",
                action="store_true",
                help="Poll once per second. Use Ctrl+C to stop.",
            )
    for cmd in ("preview", "approve", "reject", "rollback"):
        sub = add(cmd, cmd.capitalize() + " one scoped temporary restriction")
        sub.add_argument("id", type=int)
        if cmd in ("preview", "approve"):
            sub.add_argument(
                "--pause",
                action="store_true",
                help="Explicitly request a full pause instead of a cap",
            )
            sub.add_argument(
                "--cap",
                type=int,
                help="Temporary per-window attempt cap instead of a full pause",
            )
        if cmd != "preview":
            sub.add_argument(
                "--version",
                type=int,
                required=True,
                help="current_version returned by preview",
            )
    cap = add("set-limit", "Set a live per-operation request cap or remove it")
    cap.add_argument("operation")
    cap.add_argument("limit", help="Positive integer or 'off'")
    cap.add_argument("--version", type=int, required=True)
    investigate = add(
        "investigate", "Summarize recent activity, optionally running advisory checks"
    )
    investigate.add_argument(
        "--format", choices=("json", "markdown", "html"), default="markdown"
    )
    investigate.add_argument("--limit", type=int, default=10)
    investigate.add_argument(
        "--review",
        action="store_true",
        help="Run the configured model on sampled counts and statuses",
    )
    investigate.add_argument(
        "--propose",
        action="store_true",
        help="Store suspicious recommendations for human review",
    )
    investigate.add_argument(
        "--webhook",
        action="store_true",
        help="Post aggregate counts and suggested checks to PAXARC_WEBHOOK_URL",
    )
    watch = add("watch", "Review a bounded stream of new events, including successes")
    watch.add_argument("--polls", type=int, default=1)
    watch.add_argument("--interval", type=float, default=2)
    watch.add_argument("--limit", type=int, default=10)
    watch.add_argument("--propose", action="store_true")
    watch.add_argument("--webhook", action="store_true")


def _setup(args, root, db):
    if args.interactive:
        for key, question in (
            ("mode", "Guard mode (monitor, alert, protect)"),
            ("defense", "Incident mode (observe, approval, auto)"),
            ("provider", "Reviewer (" + ", ".join(PROVIDERS) + ")"),
            ("model", "Model ID if required"),
        ):
            current = getattr(args, key)
            answer = input(f"{question} [{current or 'none'}] ").strip()
            if answer:
                setattr(args, key, answer)
    settings = Settings(
        mode=args.mode,
        profile=args.profile,
        provider=args.provider,
        model=args.model,
        local_only=not args.allow_hosted,
        calls=args.calls,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        budget=args.budget,
        cost_per_call=args.cost_per_call,
        inline=args.inline,
        action=args.action,
        fallback=args.fallback,
        latency_ms=args.latency_ms,
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if db.exists() or (root / "settings.json").exists():
        raise ValueError("Existing workspace left unchanged. Pick a new --home.")
    defense = Defense(
        db,
        mode=args.defense,
        threshold=args.threshold,
        window=args.window,
        ttl=args.ttl,
        retention=args.retention,
    )
    settings.save(root)
    return {
        "guard": settings.mode,
        "profile": settings.profile,
        "provider": settings.provider,
        "defense": defense.status(),
        "next": "Run paxarc doctor, then attach guard_options to your application.",
    }


def _show(data):
    print(json.dumps(data, sort_keys=True), flush=True)


async def _reports(args, settings, defense):
    watch = args.cmd == "watch"
    review = watch or args.review
    if args.propose and not review:
        raise ValueError("--propose needs --review")
    if watch and (not 1 <= args.polls <= 86400 or not 0.1 <= args.interval <= 3600):
        raise ValueError("Expected 1–86400 polls with 0.1–3600 seconds between polls")
    if args.webhook and not os.getenv("PAXARC_WEBHOOK_URL"):
        raise ValueError("PAXARC_WEBHOOK_URL required")
    pipeline = make_pipeline(settings) if review else None
    cursor = None
    for i in range(args.polls if watch else 1):
        if i:
            await asyncio.sleep(args.interval)
        rows = defense.events(limit=args.limit)
        gap = False
        if cursor is not None:
            rows = [row for row in rows if row["id"] > cursor]
            gap = bool(rows and rows[-1]["id"] > cursor + 1)
        if rows:
            cursor = rows[0]["id"]
        elif cursor is None:
            cursor = 0
        results = (
            await review_events(defense, rows, pipeline, propose=args.propose)
            if review
            else []
        )
        report = snapshot(rows, defense.incidents(limit=args.limit), results)
        if watch:
            report.update(poll=i + 1, gap_detected=gap)
        if args.webhook and rows:
            notify(report)
        if watch or args.format == "json":
            _show(report)
        else:
            print(dashboard(report) if args.format == "html" else markdown(report))


def run(args, parser):
    root = state_dir(args.home)
    db = root / "defense.sqlite"
    try:
        if root.is_symlink() or (
            os.name == "posix"
            and root.exists()
            and (root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077)
        ):
            raise ValueError("Use an owner-only, non-symlink workspace (mode 0700)")
        if args.cmd == "setup":
            return _show(_setup(args, root, db))
        settings = Settings.load(root)
        defense = Defense(db, create=False)
        if (
            hasattr(args, "limit")
            and args.cmd != "set-limit"
            and not 1 <= args.limit <= 1000
        ):
            raise ValueError("limit must be from 1 to 1000")
        if args.cmd == "dashboard":
            from .console import serve

            return serve(defense, settings, args.port)
        if args.cmd == "storage":
            return _show(defense.storage(args.max_mb))
        if args.cmd == "undo-limit":
            return _show(defense.undo_limit(args.id, expected_version=args.version))
        if args.cmd == "suggest":
            return _show(_suggest(defense.events(args.limit)))
        if args.cmd == "analyses":
            from .supervisor import analyses

            return _show(analyses(defense, args.limit))
        if args.cmd == "supervise":
            return _supervise(args, settings, defense)
        if args.cmd in ("doctor", "status"):
            if args.cmd == "doctor":
                create_reviewer(
                    settings.provider,
                    model=settings.model,
                    local_only=settings.local_only,
                    max_tokens=settings.max_tokens,
                    timeout=settings.timeout,
                )
                if settings.provider == "jev":
                    from importlib.util import find_spec

                    if not find_spec("typesafe_sdk"):
                        raise ValueError("Install the decision extra")
                if args.connect:
                    result = asyncio.run(
                        review_events(
                            defense,
                            [
                                {
                                    "id": 0,
                                    "status": 200,
                                    "requests": 1,
                                    "failures": 0,
                                    "reason": "normal",
                                    "action": "allow",
                                    "window": 60,
                                }
                            ],
                            make_pipeline(settings),
                        )
                    )
                    if result[0]["label"] not in ("normal", "suspicious", "uncertain"):
                        raise ValueError(
                            "No valid response. Check model, credentials, budget and timeout."
                        )
                    return _show(
                        {
                            "provider": settings.provider,
                            "provider_contacted": settings.provider != "statistics",
                            "synthetic": True,
                            "label": result[0]["label"],
                        }
                    )
            return _show(
                {
                    "guard": settings.mode,
                    "profile": settings.profile,
                    "provider": settings.provider,
                    "local_only": settings.local_only,
                    "defense": defense.status(),
                    "provider_contacted": False,
                }
            )
        if args.cmd == "logs":
            last = None
            while True:
                rows = defense.events(limit=args.limit)
                if not args.follow:
                    return _show(rows)
                for row in reversed(rows):
                    if last is None or row["id"] > last:
                        _show(row)
                        last = row["id"]
                time.sleep(1)
        if args.cmd in ("incidents", "history"):
            return _show(getattr(defense, args.cmd)(limit=args.limit))
        if args.cmd == "rules":
            return _show(defense.rules())
        if args.cmd == "set-limit":
            if args.limit != "off" and not args.limit.isdecimal():
                raise ValueError("Enter a number or off")
            return _show(
                defense.set_limit(
                    args.operation,
                    None if args.limit == "off" else int(args.limit),
                    expected_version=args.version,
                )
            )
        if args.cmd == "preview":
            return _show(defense.preview(args.id, cap=args.cap, pause=args.pause))
        if args.cmd == "approve":
            return _show(
                defense.approve(
                    args.id,
                    expected_version=args.version,
                    cap=args.cap,
                    pause=args.pause,
                )
            )
        if args.cmd in ("reject", "rollback"):
            return _show(
                getattr(defense, args.cmd)(args.id, expected_version=args.version)
            )
        if args.cmd in ("watch", "investigate"):
            return asyncio.run(_reports(args, settings, defense))
    except (OSError, sqlite3.Error) as exc:
        parser.error(
            f"Workspace unavailable ({type(exc).__name__}). Check path, owner and permissions."
        )
    except (ValueError, TypeError, RuntimeError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return


def _suggest(rows):
    from collections import Counter, defaultdict
    from statistics import median

    groups = Counter(
        (r["operation"], r["scope"], r["start"])
        for r in rows
        if 200 <= r["status"] < 300
    )
    totals = defaultdict(list)
    for (op, _, _), count in groups.items():
        totals[op].append(count)
    return [
        {
            "operation": op,
            "successful_windows": len(items),
            "candidate": max(2, round(2 * median(items))) if len(items) >= 3 else None,
            "applied": False,
        }
        for op, items in sorted(totals.items())
    ]


def _supervise(args, settings, defense):
    from .supervisor import Supervisor

    if (
        not 0.1 <= args.interval <= 3600
        or args.renew_seconds is not None
        and not 60 <= args.renew_seconds <= 86400
    ):
        raise ValueError("Use interval 0.1–3600 seconds and renewal 60–86400 seconds")
    if args.webhook and not os.getenv("PAXARC_WEBHOOK_URL"):
        raise ValueError("PAXARC_WEBHOOK_URL required")
    worker = Supervisor(defense, settings, propose=args.propose)
    start = time.monotonic()
    while True:
        stats = worker.poll(args.limit)
        if args.once or stats["reviewed"]:
            _show(stats)
        if args.webhook and stats["suspicious"]:
            notify(stats)
        if args.once:
            return
        if not worker.remaining and not args.renew_seconds:
            if settings.provider != "statistics":
                raise ValueError(
                    "Worker allowance exhausted. Review usage before restarting or configure --renew-seconds"
                )
            # Local statistics are free. Throttle at the poll rate.
            if not settings.calls:
                raise ValueError("No calls configured")
            worker.remaining = worker.allowance
        time.sleep(args.interval)
        if args.renew_seconds and time.monotonic() - start >= args.renew_seconds:
            worker.remaining = worker.allowance
            start = time.monotonic()
