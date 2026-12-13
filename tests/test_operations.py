"""Only in-process examples, no model downloads, accounts or HTTP listeners."""

import io
import json
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paxarc import protect
from paxarc.cli import main
from paxarc.providers import Budgeted, ScoredModel, create_reviewer
from paxarc.settings import Settings, guard_options


@pytest.fixture
def command(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in (
        "PAXARC_MODE",
        "PAXARC_HOME",
        "PAXARC_PROVIDER",
        "PAXARC_MODEL",
        "PAXARC_OLLAMA_URL",
    ):
        monkeypatch.delenv(name, raising=False)

    def invoke(*args, raw=False):
        monkeypatch.setattr(sys, "argv", ["paxarc", *args])
        main()
        value = capsys.readouterr().out
        return value if raw else json.loads(value)

    return invoke


def client():
    app = FastAPI()

    @app.get("/export")
    def export():
        return {"ok": True}

    def trusted(_):
        return {
            "tenant": "hidden-tenant",
            "actor": "hidden-actor",
            "operation": "private-report",
        }

    guard = protect(app, **guard_options(trusted, sensitive=("/export",)))
    return TestClient(app), guard


def test_operator_lifecycle(command):
    command("setup", "--mode", "protect", "--threshold", "2")
    with pytest.raises(SystemExit):
        command("setup")
    assert command("doctor")["provider_contacted"] is False
    assert command("status")["guard"] == "protect"
    api, guard = client()
    assert [api.get("/export").status_code for _ in range(2)] == [200, 200]
    assert command("incidents")[0]["state"] == "pending"
    impact = command("preview", "1")
    assert impact["would_block"] == 2
    command("approve", "1", "--version", str(impact["current_version"]))
    assert api.get("/export").status_code == 429
    with pytest.raises(SystemExit):
        command("rollback", "1", "--version", "0")
    command("rollback", "1", "--version", "1")
    assert api.get("/export").status_code == 200
    assert command("logs")[1]["reason"] == "adaptive_block"
    assert len(command("history")) >= 2
    command("set-limit", "private-report", "1", "--version", "2")
    assert command("rules")[0]["cap"] == 1
    assert api.get("/export").status_code == 429
    command("set-limit", "private-report", "off", "--version", "3")
    assert api.get("/export").status_code == 200
    assert guard.defense.rules() == []
    for fmt in ("markdown", "json", "html"):
        output = command("investigate", "--format", fmt, "--review", raw=True)
        for private in (
            "hidden-actor",
            "private-report",
            "hidden-tenant",
            impact["scope"],
            "/export",
        ):
            assert private not in output
        if fmt == "html":
            assert "default-src 'none'" in output
        if fmt == "json":
            assert json.loads(output)["actions"]["block"] == 2


def test_queue_all_review_then_reject(command):
    command("setup", "--mode", "protect", "--threshold", "100")
    api, _ = client()
    for _ in range(85):
        assert api.get("/export").status_code == 200
    assert not command("incidents")
    report = command("watch", "--limit", "1", "--propose")
    assert report["flagged_successes"] == 1
    assert command("incidents")[0]["reason"] == "review"
    assert api.get("/export").status_code == 200
    command("reject", "1", "--version", "0")
    assert command("incidents")[0]["state"] == "rejected"
    assert api.get("/export").status_code == 200


def test_doctor_settings(command, monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        command("status")
    with pytest.raises(SystemExit):
        command("setup", "--provider", "openai")
    answers = iter(["monitor", "observe", "statistics", ""])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    command("setup", "--interactive")
    assert command("status")["defense"]["mode"] == "observe"
    monkeypatch.setenv("PAXARC_MODE", "protect")
    assert command("doctor")["guard"] == "protect"
    with pytest.raises(SystemExit):
        command("investigate", "--propose")
    with pytest.raises(SystemExit):
        command("logs", "--limit", "-1")
    (tmp_path / ".paxarc/settings.json").write_text('{"unexpected":true}')
    with pytest.raises(SystemExit):
        command("doctor")


def test_confidence_and_budget():
    classifier = ScoredModel(lambda inputs: inputs["p"], threshold=0.8)
    assert [classifier.analyze({"p": v}, "") for v in (0.1, 0.5, 0.9)] == [
        "normal",
        "uncertain",
        "suspicious",
    ]
    with pytest.raises(ValueError):
        classifier.analyze({"p": float("nan")}, "")
    bounded = Budgeted(classifier, calls=4, cost_per_call=10, budget=15)
    bounded.analyze({"p": 0.2}, "")
    with pytest.raises(RuntimeError):
        bounded.analyze({"p": 0.2}, "")
    with pytest.raises(ValueError):
        Settings(budget=100)


@pytest.mark.parametrize(
    "provider", ["openai", "anthropic", "compatible", "gemini", "jev"]
)
def test_offline_default(provider):
    with pytest.raises(ValueError):
        create_reviewer(provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic", "compatible", "ollama"])
def test_provider_contract(provider, monkeypatch):
    from paxarc import providers, review

    monkeypatch.setenv("OPENAI_API_KEY", "example-openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example-anthropic")
    monkeypatch.setenv(
        "PAXARC_COMPATIBLE_URL", "https://model.invalid/v1/chat/completions"
    )
    monkeypatch.delenv("PAXARC_COMPATIBLE_KEY", raising=False)
    monkeypatch.delenv("PAXARC_OLLAMA_URL", raising=False)
    responses = []

    class Fake:
        def open(self, request, timeout):
            data = json.loads(request.data)
            assert data["model"] == "example"
            content = '{"label":"normal"}'
            if provider == "openai":
                assert request.host == "api.openai.com"
                assert request.get_header("Authorization") == "Bearer example-openai"
                assert data["max_completion_tokens"] == 51
            elif provider == "anthropic":
                assert request.host == "api.anthropic.com"
                assert request.get_header("X-api-key") == "example-anthropic"
                assert data["max_tokens"] == 51
            else:
                assert request.get_header("Authorization") is None
            row = {"message": {"content": content}}
            if provider == "anthropic":
                row = {
                    "content": [{"type": "text", "text": content}],
                    "stop_reason": "end_turn",
                }
            elif provider != "ollama":
                row = {"choices": [row]}
            else:
                assert data["options"]["num_predict"] == 51
            responses.append(row)
            return io.BytesIO(json.dumps(row).encode())

    for mod in (providers, review):
        monkeypatch.setattr(mod, "build_opener", lambda *_: Fake())
    model = create_reviewer(
        provider, local_only=provider == "ollama", model="example", max_tokens=51
    )
    assert model.analyze({"requests": 3}, "Review") == "normal"
    assert len(responses) == 1


def test_loopback_and_webhook(command, monkeypatch):
    from paxarc import investigation

    monkeypatch.setenv("PAXARC_OLLAMA_URL", "https://example.invalid/api/chat")
    with pytest.raises(ValueError):
        create_reviewer("ollama", model="local")
    monkeypatch.setenv("PAXARC_WEBHOOK_URL", "https://notify.invalid/hook")
    sent = []

    class Fake:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            response = io.BytesIO()
            response.status = 204
            return response

    monkeypatch.setattr(investigation, "build_opener", lambda *_: Fake())
    command("setup")
    api, _ = client()
    api.get("/export")
    result = command("investigate", "--format", "json", "--webhook")
    assert sent == [result] and "private-report" not in json.dumps(sent)
    monkeypatch.setenv("PAXARC_WEBHOOK_URL", "http://notify.invalid/hook")
    with pytest.raises(SystemExit):
        command("investigate", "--webhook")


def test_watcher_cursor_and_gap(command, monkeypatch):
    from paxarc import operations

    command("setup")
    api, _ = client()
    api.get("/export")

    async def new_traffic(interval):
        for _ in range(3):
            api.get("/export")

    monkeypatch.setattr(operations.asyncio, "sleep", new_traffic)
    lines = command("watch", "--polls", "2", "--limit", "1", raw=True)
    first, second = map(json.loads, lines.splitlines())
    assert first["poll"] == 1 and first["gap_detected"] is False
    assert second["poll"] == 2 and second["gap_detected"] is True
    assert first["actions"] == second["actions"] == {"allow": 1}


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_incomplete_response_never_trusted(monkeypatch, provider):
    from paxarc import review

    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    result = {"message": {"content": '{"label":"suspicious"}'}}
    if provider == "ollama":
        result["done_reason"] = "length"
    else:
        result = {"choices": [dict(result, finish_reason="length")]}

    class Fake:
        def open(self, request, timeout):
            return io.BytesIO(json.dumps(result).encode())

    monkeypatch.setattr(review, "build_opener", lambda *_: Fake())
    model = create_reviewer(provider, model="demo", local_only=False)
    with pytest.raises(ValueError, match="Incomplete"):
        model.analyze({}, "Review")
