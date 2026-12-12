"""Run bounded local review batches or inspect recent findings offline."""

import argparse
import asyncio
import json
import signal
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from .durable import _DB_ID, SQLiteInbox, _prepare
from .engine import Event
from .findings import Finding
from .pipeline import Pipeline, Stage
from .review import Statistics


def _summary(reviews):
    layers = defaultdict(Counter)
    labels = Counter()
    count = comparable = disagreements = 0
    for review in reviews:
        count += 1
        votes = []
        for finding in review:
            layers[finding.layer][finding.label] += 1
            labels[finding.label] += 1
            if finding.label in ("normal", "suspicious"):
                votes.append(finding.label)
        if len(votes) >= 2:
            comparable += 1
            if len(set(votes)) > 1:
                disagreements += 1
    total = labels.total()
    return {
        "reviews": count,
        "findings": total,
        "layers": dict(layers),
        "comparable": comparable,
        "disagreements": disagreements,
        "disagreement_rate": disagreements / comparable if comparable else None,
        "unavailable_rate": labels["unavailable"] / total if total else None,
        "skipped_rate": labels["skipped"] / total if total else None,
    }


def _report(path, limit):
    # SQLiteInbox.results() also prunes expired rows. This mode must never drain
    # or prune. Stream two adjacent windows from the same read snapshot.
    uri = _prepare(path, create=False).removesuffix("?mode=rw") + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        if db.execute("PRAGMA application_id").fetchone()[0] != _DB_ID:
            raise ValueError("Expected a Paxarc inbox")
        rows = db.execute(
            "SELECT findings FROM results WHERE expires > ? ORDER BY id DESC LIMIT ?",
            (time(), 2 * limit),
        )
        reviews = (
            tuple(Finding.from_dict(item) for item in json.loads(data))
            for (data,) in rows
        )
        return {
            "recent": _summary(islice(reviews, limit)),
            "previous": _summary(reviews),
        }


def _emit(data):
    print(json.dumps(data, separators=(",", ":")), flush=True)


async def _run(inbox, limit, polls=1, interval=1):
    pipeline = Pipeline((Stage("1", "volume", Statistics()),))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop(signum, frame):
        loop.call_soon_threadsafe(stop.set)

    # Let the active bounded batch commit before exiting, including on Ctrl+C.
    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, request_stop)
        for poll in range(1, polls + 1):
            if stop.is_set():
                break
            batch = await inbox.drain(pipeline, limit=limit)
            _emit(
                {
                    "poll": poll,
                    "pending": inbox.pending,
                    "dropped": inbox.dropped,
                    **_summary(batch),
                }
            )
            if poll < polls:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    pass
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _demo():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "example.sqlite"
        inbox = SQLiteInbox(path, flagged_only=False)
        for reason, status, requests in (
            ("normal", 200, 10),
            ("rate_limit", 429, 100),
            ("ownership", 403, 1),
            ("normal", 200, 95),
        ):
            inbox.submit(Event(0, "example", "*", status, requests, 0, reason, "log"))
        asyncio.run(_run(SQLiteInbox(path, create=False), 4))
        _emit(_report(path, 2))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m paxarc.worker", description=__doc__, allow_abbrev=False
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="Drain one local batch")
    mode.add_argument("--polls", type=int, help="Drain 1 to 10000 batches")
    mode.add_argument("--report", action="store_true", help="Read two result windows")
    mode.add_argument("--demo", action="store_true", help="Run a temporary example")
    parser.add_argument("--db", type=Path, help="Existing private SQLite inbox")
    parser.add_argument("--limit", type=int, help="Batch or window size (default 32)")
    parser.add_argument(
        "--interval", type=float, help="Seconds between polls (default 1)"
    )
    parser.add_argument(
        "--max-results", type=int, help="Stored review cap (default 256)"
    )
    args = parser.parse_args(argv)
    if args.demo:
        if any(
            v is not None
            for v in (args.db, args.limit, args.interval, args.max_results)
        ):
            parser.error("--demo takes no other options")
    elif args.db is None:
        parser.error("--db is required")
    if args.report and args.max_results is not None:
        parser.error("--max-results applies only to draining")
    if args.interval is not None and (
        args.polls is None or not 0.1 <= args.interval <= 3600
    ):
        parser.error("--interval requires --polls and 0.1 to 3600 seconds")
    for name in ("limit", "polls", "max_results"):
        value = getattr(args, name)
        if value is not None and not 1 <= value <= 10000:
            parser.error(f"--{name.replace('_', '-')} must be between 1 and 10000")

    limit = args.limit or 32
    try:
        if args.demo:
            _demo()
        elif args.report:
            _emit(_report(args.db, limit))
        else:
            inbox = SQLiteInbox(
                args.db, create=False, max_results=args.max_results or 256
            )
            asyncio.run(_run(inbox, limit, args.polls or 1, args.interval or 1))
    except FileNotFoundError:
        parser.exit(1, "Inbox not found. Supply an existing SQLite inbox.\n")
    except PermissionError:
        parser.exit(1, "Check private inbox file and directory permissions.\n")
    except Exception:  # noqa: BLE001 - do not log stored values or SQLite errors
        parser.exit(1, "Review failed. Check inbox format, availability and storage.\n")


if __name__ == "__main__":
    main()
