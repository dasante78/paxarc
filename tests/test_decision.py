import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from paxarc.decision import DecisionModel
from paxarc.engine import Event
from paxarc.pipeline import Pipeline, Stage
from paxarc.signals import Signal, SignalSchema


@pytest.fixture
def sdk(monkeypatch):
    sdk = MagicMock()
    monkeypatch.setitem(sys.modules, "typesafe_sdk", sdk)
    return sdk


def decision(label):
    return SimpleNamespace(choices={"label": SimpleNamespace(choice=label)})


@pytest.mark.parametrize("label", ["normal", "suspicious", "uncertain"])
def test_jev_remote_projection(sdk, label):
    client = sdk.TypeSafeClient.return_value.__enter__.return_value
    client.system_one.return_value = decision(label)
    model = DecisionModel(timeout=0.5)
    with pytest.raises(ValueError, match="remote"):
        Stage("1.5", "jev", model)
    stage = Stage("1.5", "jev", model, destination="remote", prompt="Review counts")
    event = Event(1, "actor", "/private", 401, 5, 2, "auth_failure", "flag")
    schema = SignalSchema((Signal("tier", "str", ("remote",)), Signal("local", "int")))
    _, finding = asyncio.run(
        Pipeline((stage,)).run(
            event, schema=schema, values={"tier": "basic", "local": 3}
        )
    )

    assert finding.label == label
    sdk.RetryPolicy.assert_called_once_with(max_retries=0)
    sdk.TypeSafeClient.assert_called_once_with(
        base_url="https://api.typesafe.ai",
        model="jev-latest",
        timeout=0.5,
        retry=sdk.RetryPolicy.return_value,
    )
    sdk.TypeSafeClient.return_value.__exit__.assert_called_once()
    assert sdk.Choice.call_args.kwargs["instructions"] == "Review counts"
    assert set(sdk.Choice.call_args.kwargs["criteria"]) == {
        "normal",
        "suspicious",
        "uncertain",
    }
    client.system_one.assert_called_once_with(
        state={
            "requests": 5,
            "failures": 2,
            "status": 401,
            "sensitive": True,
            "window": 60,
            "tier": "basic",
        },
        questions={"label": sdk.Choice.return_value},
    )


@pytest.mark.parametrize("label", ["block", "normal ", None, {"label": "normal"}])
def test_invalid_choice(sdk, label):
    client = sdk.TypeSafeClient.return_value.__enter__.return_value
    client.system_one.return_value = decision(label)
    with pytest.raises(ValueError, match="Unexpected decision label"):
        DecisionModel().analyze({}, "Review")


def test_provider_failure_is_advisory(sdk):
    client = sdk.TypeSafeClient.return_value.__enter__.return_value
    client.system_one.side_effect = TimeoutError("provider details")
    stage = Stage("1.5", "jev", DecisionModel(), destination="remote")
    event = Event(1, "actor", "*", 200, 1, 0, "normal", "allow")
    guard, finding = asyncio.run(Pipeline((stage,)).run(event))
    assert guard.label == "normal"
    assert finding.label == "unavailable"
    assert "provider details" not in repr(finding)
    sdk.TypeSafeClient.return_value.__exit__.assert_called_once()


def test_optional_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "typesafe_sdk", None)
    model = DecisionModel()
    with pytest.raises(RuntimeError, match=r"paxarc\[decision\]"):
        model.analyze({}, "Review")


@pytest.mark.parametrize("timeout", [0, -1, True, 61, float("nan"), float("inf"), None])
def test_invalid_timeout(timeout):
    with pytest.raises(ValueError):
        DecisionModel(timeout=timeout)


def test_jev_sdk_with_in_memory_transport(monkeypatch):
    """Exercise the installed provider SDK without contacting any endpoint."""
    typesafe = pytest.importorskip("typesafe_sdk")
    import httpx2

    calls = []

    def respond(request):
        calls.append(request.url.host)
        return httpx2.Response(
            200,
            json={
                "model": "jev-latest",
                "usage": {},
                "answers": {
                    "label": {
                        "type": "choice",
                        "choice": "normal",
                        "confidence": 1.0,
                        "probabilities": {
                            "normal": 1.0,
                            "suspicious": 0.0,
                            "uncertain": 0.0,
                        },
                    }
                },
            },
        )

    client = typesafe.TypeSafeClient
    monkeypatch.setattr(
        typesafe,
        "TypeSafeClient",
        lambda **kw: client(
            **kw, api_key="synthetic", transport=httpx2.MockTransport(respond)
        ),
    )
    assert DecisionModel().analyze({"status": 200}, "Review") == "normal"
    assert calls == ["api.typesafe.ai"]
