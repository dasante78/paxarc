"""Offline, opt-in advisory reviews. No tool calls or enforcement interface."""

import json
import math
from typing import Protocol
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .engine import Event


class Model(Protocol):
    def analyze(self, signals: dict, prompt: str) -> str: ...


class Statistics:
    def __init__(self, mean=40, sd=15):
        if not math.isfinite(mean) or not math.isfinite(sd) or sd <= 0:
            raise ValueError("Expected a finite mean and positive standard deviation")
        self.mean, self.sd = mean, sd

    def analyze(self, signals, prompt):
        z = (signals["requests"] - self.mean) / self.sd
        return "suspicious" if z >= 3 else "normal"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ChatModel:
    """Ollama or OpenAI-compatible JSON chat endpoint supplied by the operator."""

    def __init__(self, endpoint, model, *, ollama=False, token=None):
        u = urlsplit(endpoint)
        if (
            u.username is not None
            or not u.hostname
            or not (
                u.scheme == "https"
                or (
                    u.scheme == "http"
                    and u.hostname in {"127.0.0.1", "localhost", "::1"}
                )
            )
        ):
            raise ValueError("Use HTTPS or local HTTP")
        self.endpoint, self.model, self.ollama, self.token = (
            endpoint,
            model,
            ollama,
            token,
        )

    def analyze(self, signals, prompt):
        messages = [
            {
                "role": "system",
                "content": prompt
                + ' Return only JSON with one key "label" set to normal, suspicious or uncertain.',
            },
            {"role": "user", "content": json.dumps(signals)},
        ]
        data = dict(model=self.model, messages=messages, stream=False)
        if self.ollama:
            data.update(
                format={
                    "type": "object",
                    "properties": {
                        "label": {
                            "type": "string",
                            "enum": ["normal", "suspicious", "uncertain"],
                        }
                    },
                    "required": ["label"],
                    "additionalProperties": False,
                },
                options={"num_predict": 128, "temperature": 0, "seed": 27},
            )
        else:
            data.update(response_format={"type": "json_object"}, max_tokens=512)
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = Request(
            self.endpoint, data=json.dumps(data).encode(), headers=headers
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            request, timeout=8
        ) as res:
            raw = json.loads(res.read(65536))
        content = (raw if self.ollama else raw["choices"][0])["message"]["content"]
        result = json.loads(content)
        if set(result) != {"label"}:
            raise ValueError("Unexpected model response")
        return result["label"]


def review(
    event: Event,
    p,
    *,
    fast: Model | None = None,
    reasoning: Model | None = None,
    stats=None,
):
    signals = dict(
        requests=event.requests,
        failures=event.failures,
        status=event.status,
        sensitive=event.route != "*",
        window=p["window"],
    )

    def ask(model):
        try:
            label = model.analyze(signals.copy(), p["prompt"])
            if type(label) is str and label in ("normal", "suspicious", "uncertain"):
                return label
        except Exception:
            pass
        return "unavailable"

    strategy = p["review"]
    if strategy == "none":
        return "disabled"
    if strategy == "statistics":
        return ask(stats or Statistics())
    if strategy == "reasoning":
        return ask(reasoning)
    first = ask(fast)
    return ask(reasoning) if strategy == "cascade" and first == "uncertain" else first
