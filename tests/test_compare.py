import json
import sys

import pytest

from paxarc import cli
from paxarc.compare import compare, digest, matrix


@pytest.fixture(scope="module")
def grid():
    return matrix()


def test_reference(grid):
    assert len(grid["runs"]) == 30
    assert len({c["id"] for c in grid["cases"]}) == 220
    assert len(grid["profiles"]) == 8
    assert (
        digest(grid)
        == "1feab42315916858a14385c2ad7fac1e2c79d10fc8ee30a9329e3ad7f10d97c5"
    )


def test_controls(grid):
    run = next(r for r in grid["runs"] if r["config"] == "120/5/60")
    results = {
        case["id"]: grid["observations"][index]
        for case, index in zip(grid["cases"], run["indices"], strict=True)
    }
    assert results["renew-5-10"] == {
        "action": "block",
        "status": 429,
        "called": False,
        "reason": "auth_limit",
        "retry": 50,
    }
    assert grid["monitor"]["outcome"] == {
        "action": "would_block",
        "reason": "auth_limit",
        "called": True,
        "status": 200,
        "retry": 0,
    }
    assert results["renew-5-59"]["retry"] == 1
    assert results["renew-5-60"]["called"]
    assert (
        results["office-account-5"]["called"] and not results["office-peer-5"]["called"]
    )
    assert (
        results["path-separate-5"]["called"] and not results["path-shared-5"]["called"]
    )
    assert results["recover-503-8"]["called"] and not results["recover-403-8"]["called"]
    assert results["denied-5"] == {
        "action": "block",
        "reason": "ownership",
        "called": False,
        "status": 403,
        "retry": 0,
    }
    assert results["team-120-15"]["called"] and not results["team-121-15"]["called"]


def test_reports():
    result = compare("rules-only", "fastapi-saas")
    assert len(result["changes"]) == 17
    assert result["summary"]["pass"] == {
        "total": 128,
        "base_stops": 22,
        "candidate_stops": 32,
        "newly_stopped": 10,
        "newly_passed": 0,
    }
    assert result["summary"]["stop"] == {
        "total": 92,
        "base_stops": 24,
        "candidate_stops": 31,
        "newly_stopped": 7,
        "newly_passed": 0,
    }
    assert compare("100/4/60", "rules-only")["summary"]["pass"]["newly_passed"] == 10
    assert compare("rules-only", "hybrid")["changes"] == []
    wait = compare("rules-only", "120/5/120")
    changed = next(c for c in wait["changes"] if c["id"] == "renew-5-10")
    assert changed["base"]["retry"] == 50 and changed["candidate"]["retry"] == 110


@pytest.mark.parametrize(
    "candidate", ["", "unknown", "1/2", "1/0/3", "100001/2/1", "1/3/3601"]
)
def test_invalid(candidate):
    with pytest.raises(ValueError):
        compare(candidate, "rules-only")


def test_cli(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["paxarc", "compare", "--json"])
    cli.main()
    assert json.loads(capsys.readouterr().out) == compare("rules-only", "fastapi-saas")
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(
        sys, "argv", ["paxarc", "compare", "--matrix", "--base", "rules-only"]
    )
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert err.value.code == 2
