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

    def __init__(
        self,
        endpoint,
        model,
        *,
        ollama=False,
        token=None,
        max_tokens=None,
        openai=False,
        timeout=8,
    ):
        if max_tokens is not None and (
            type(max_tokens) is not int or not 1 <= max_tokens <= 4096
        ):
            raise ValueError("max_tokens must be between 1 and 4096")
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ValueError("Invalid model timeout")
        self.max_tokens, self.openai, self.timeout = max_tokens, openai, timeout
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
        result = self.generate(
            signals,
            prompt
            + ' Return only JSON with one key "label" set to normal, suspicious or uncertain.',
        )
        if (
            type(result) is not dict
            or set(result) != {"label"}
            or result["label"] not in ("normal", "suspicious", "uncertain")
        ):
            raise ValueError("Unexpected model response")
        return result["label"]

    def generate(self, signals, prompt, schema=None):
        messages = [
            {
                "role": "system",
                "content": prompt,
            },
            {"role": "user", "content": json.dumps(signals, separators=(",", ":"),allow_nan=False)},
        ]
        data = {"model": self.model, "messages": messages, "stream": False}
        if self.ollama:
            data.update(
                format=schema
                or {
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
                options={
                    "num_predict": self.max_tokens or 128,
                    "temperature": 0,
                    "seed": 27,
                },
            )
        else:
            data.update(response_format={"type": "json_object"})
            data["max_completion_tokens" if self.openai else "max_tokens"] = (
                self.max_tokens or 512
            )
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = Request(
            self.endpoint, data=json.dumps(data).encode(), headers=headers
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            request, timeout=self.timeout
        ) as res:
            payload = res.read(65537)
            if len(payload) > 65536:
                raise ValueError("Oversized response")
            raw = json.loads(payload)
        result_row = raw if self.ollama else raw["choices"][0]
        if self.ollama:
            if raw.get("done") is False or raw.get("done_reason", "stop") != "stop":
                raise ValueError("Incomplete model response")
        elif result_row.get("finish_reason", "stop") != "stop":
            raise ValueError("Incomplete model response")
        content = result_row["message"]["content"]
        return json.loads(content)


def review(
    event: Event,
    p,
    *,
    fast: Model | None = None,
    reasoning: Model | None = None,
    stats=None,
):
    signals = {
        "requests": event.requests,
        "failures": event.failures,
        "status": event.status,
        "sensitive": event.route != "*",
        "window": p["window"],
    }

    def ask(model):
        try:
            label = model.analyze(signals.copy(), p["prompt"])
            if type(label) is str and label in ("normal", "suspicious", "uncertain"):
                return label
        except Exception:  # noqa: BLE001 - isolate optional reviewers
            return "unavailable"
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
