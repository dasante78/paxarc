import asyncio
import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from paxarc import Event, Pipeline, Signal, SignalSchema, Stage, Statistics
from paxarc.durable import SQLiteInbox
from paxarc.worker import main

EVENT = Event(0, "hidden-actor", "/hidden-route", 403, 1, 0, "ownership", "block")


@pytest.fixture
def path(tmp_path):
    return tmp_path / "private #1.sqlite"


def run(capsys, *args):
    main(list(map(str, args)))
    captured = capsys.readouterr()
    assert not captured.err and "hidden" not in captured.out
    return [json.loads(line) for line in captured.out.splitlines()]


def test_demo_is_temporary(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    batch, windows = run(capsys, "--demo")
    assert batch["reviews"] == 4 and batch["disagreement_rate"] == 0.5
    assert windows["recent"]["disagreement_rate"] == 1
    assert windows["previous"]["disagreement_rate"] == 0
    assert not list(tmp_path.iterdir())


def test_once_then_poll_and_limit(capsys, path, monkeypatch):
    inbox = SQLiteInbox(path, max_pending=3, persist_fields=("tier",))
    schema = SignalSchema((Signal("tier", "str"),))
    assert inbox.submit(EVENT, {"tier": "hidden-tier"}, schema)
    for requests in (84, 85):
        assert inbox.submit(replace(EVENT, requests=requests))
    assert not inbox.submit(EVENT)
    analyze = Statistics.analyze
    calls = []

    def capture(self, signals, prompt):
        calls.append(signals)
        return analyze(self, signals, prompt)

    monkeypatch.setattr(Statistics, "analyze", capture)
    args = ("--db", path, "--limit", 1, "--max-results", 2)
    (batch,) = run(capsys, *args, "--once")
    assert batch["pending"] == 2 and batch["dropped"] == 1
    assert batch["layers"] == {"0": {"suspicious": 1}, "1": {"normal": 1}}
    assert batch["disagreements"] == 1
    polls = run(capsys, *args, "--polls", 3, "--interval", 0.1)
    assert [p["poll"] for p in polls] == [1, 2, 3]
    assert [p["pending"] for p in polls] == [1, 0, 0]
    assert [p["reviews"] for p in polls] == [1, 1, 0]
    assert polls[2]["unavailable_rate"] is None
    assert [s["requests"] for s in calls] == [1, 84, 85]
    assert all("tier" not in s for s in calls)
    assert [r[1].label for r in inbox.results()] == ["suspicious", "normal"]


def test_report_only_recent_unexpired_findings(capsys, path, monkeypatch):
    class Unavailable:
        def analyze(self, signals, prompt):
            raise ValueError("hidden-error")

    inbox = SQLiteInbox(path)
    for _ in range(2):
        assert inbox.submit(EVENT)
    asyncio.run(inbox.drain(Pipeline(())))
    pipeline = Pipeline(
        (
            Stage("1", "hidden-volume", Statistics()),
            Stage("1.5", "hidden-choice", Unavailable(), when="uncertain"),
            Stage("2", "hidden-model", Unavailable()),
        )
    )
    assert inbox.submit(EVENT)
    asyncio.run(inbox.drain(pipeline))
    expiring = SQLiteInbox(path, retention_seconds=1)
    assert expiring.submit(EVENT)
    asyncio.run(expiring.drain(Pipeline(())))
    assert inbox.submit(EVENT)
    before = path.read_bytes()
    monkeypatch.setattr("paxarc.worker.time", lambda: 10**10)
    args = ("--db", path, "--report", "--limit", 1)
    (empty,) = run(capsys, *args)
    assert empty["recent"]["reviews"] == 0
    assert empty["recent"]["skipped_rate"] is None
    assert empty["previous"]["disagreement_rate"] is None
    with closing(sqlite3.connect(path)) as db:
        expiry = db.execute("SELECT min(expires) FROM results").fetchone()[0]
    monkeypatch.setattr("paxarc.worker.time", lambda: expiry)
    (report,) = run(capsys, *args)
    assert report["recent"] == {
        "reviews": 1,
        "findings": 4,
        "layers": {
            "0": {"suspicious": 1},
            "1": {"normal": 1},
            "1.5": {"skipped": 1},
            "2": {"unavailable": 1},
        },
        "comparable": 1,
        "disagreements": 1,
        "disagreement_rate": 1,
        "unavailable_rate": 0.25,
        "skipped_rate": 0.25,
    }
    assert report["previous"]["reviews"] == 1
    assert report["previous"]["disagreement_rate"] is None
    assert before == path.read_bytes() and inbox.pending == 1


@pytest.mark.parametrize("mode", ["--once", "--report"])
def test_refuse_missing_empty_and_unrelated_files(capsys, path, mode):
    args = ["--db", str(path), mode]
    with pytest.raises(SystemExit, match="1"):
        main(args)
    assert not path.exists()
    path.touch(mode=0o600)
    with pytest.raises(SystemExit, match="1"):
        main(args)
    assert not path.read_bytes()
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE hidden (value TEXT)")
    before = path.read_bytes()
    with pytest.raises(SystemExit, match="1"):
        main(args)
    assert before == path.read_bytes()
    assert "hidden" not in capsys.readouterr().err


def test_storage_failure_hides_private_error_and_preserves_lease(capsys, path):
    inbox = SQLiteInbox(path, max_attempts=2)
    assert inbox.submit(EVENT)
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER stop BEFORE INSERT ON results BEGIN
                      SELECT RAISE(ABORT, 'hidden-details'); END""")
    handlers = [signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)]
    with pytest.raises(SystemExit, match="1"):
        main(["--db", str(path), "--once"])
    captured = capsys.readouterr()
    assert not captured.out and "hidden" not in captured.err
    assert "Review failed" in captured.err
    assert handlers == [
        signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)
    ]
    assert inbox.pending == 1 and not inbox.results()


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--demo"],
        ["--once", "--limit", "0"],
        ["--polls", "10001"],
        ["--polls", "2", "--interval", "nan"],
        ["--once", "--max-results", "0"],
        ["--report", "--once"],
        ["--report", "--max-results", "1"],
    ],
)
def test_validate_before_opening(path, args):
    inbox = SQLiteInbox(path)
    assert inbox.submit(EVENT)
    with pytest.raises(SystemExit, match="2"):
        main(["--db", str(path), *args])
    assert inbox.pending == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals and pipe polling")
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_shutdown_during_interval(path, signum):
    inbox = SQLiteInbox(path)
    assert inbox.submit(EVENT) and inbox.submit(EVENT)
    cmd = [
        sys.executable,
        "-m",
        "paxarc.worker",
        "--db",
        str(path),
        "--polls",
        "2",
        "--interval",
        "60",
        "--limit",
        "1",
    ]
    with subprocess.Popen(
        cmd, cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE
    ) as process:
        try:
            assert select.select([process.stdout], [], [], 5)[0]
            assert json.loads(process.stdout.readline())["pending"] == 1
            process.send_signal(signum)
            assert process.wait(timeout=5) == 0
        finally:
            if process.poll() is None:
                process.kill()
    assert inbox.pending == 1 and len(inbox.results()) == 1
