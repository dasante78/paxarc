import json
import sys

import pytest

from paxarc.cli import main


def test_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    def invoke(*words):
        monkeypatch.setattr(sys, "argv", ["paxarc", *words])
        main()
        return capsys.readouterr().out

    invoke("init", "--profile", "hybrid")
    root = tmp_path / ".paxarc"
    with pytest.raises(SystemExit):
        invoke("init")
    assert json.loads((root / "config.json").read_text()) == {
        "profile": "hybrid",
        "mode": "monitor",
    }
    spec = {
        "paths": {
            "/billing": {"get": {"security": [{"user": []}], "description": "private"}}
        }
    }
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    invoke("analyze", "spec.json")
    routes = (root / "routes.json").read_text()
    assert "private" not in routes and "billing" in routes
    e = {
        "timestamp": 1,
        "actor": "private",
        "route": "*",
        "status": 200,
        "requests": 100,
        "failures": 0,
        "reason": "normal",
        "action": "allow",
    }
    (root / "events.jsonl").write_text(json.dumps(e) + "\n")
    assert json.loads(invoke("dashboard"))["recent"] == 1
    assert json.loads(invoke("review", "cpu-light"))["advisory"] == "suspicious"
