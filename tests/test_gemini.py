import asyncio
import io
import json

import pytest

from paxarc import Event, GeminiDecisionModel, Pipeline, Stage


@pytest.mark.parametrize("choice", ["normal", "uncertain", "suspicious", "block"])
def test_gemini_contract(monkeypatch, choice):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")

    def send(self, req, timeout):
        assert (
            req.full_url == "https://generativelanguage.googleapis.com/v1beta/decisions"
        )
        assert req.get_header("X-goog-api-key") == "synthetic"
        assert timeout == 2
        data = json.loads(req.data)
        assert data["model"] == "gemini-decision-1"
        assert json.loads(data["input"]) == dict(
            status=403, requests=7, failures=2, sensitive=True, window=60
        )
        q = data["questions"]["label"]
        assert q["type"] == "choice" and set(q["criteria"]) == {
            "normal",
            "uncertain",
            "suspicious",
        }
        return io.BytesIO(
            json.dumps(
                {"answers": {"label": {"type": "choice", "choice": choice}}}
            ).encode()
        )

    monkeypatch.setattr("urllib.request.OpenerDirector.open", send)
    model = GeminiDecisionModel()
    with pytest.raises(ValueError):
        Stage("1.5", "gemini", model)
    pipeline = Pipeline((Stage("1.5", "gemini", model, destination="remote"),))
    event = Event(1, "private", "/private", 403, 7, 2, "ownership", "block")
    result = asyncio.run(pipeline.run(event))
    assert result[1].label == ("unavailable" if choice == "block" else choice)


def test_gemini_missing_key_and_bounds(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        GeminiDecisionModel().analyze({}, "Review")
    with pytest.raises(ValueError):
        GeminiDecisionModel(timeout=True)
