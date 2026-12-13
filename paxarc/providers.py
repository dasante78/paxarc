"""Opt-in advisory model clients. Configuration never carries API credentials."""

import json
import math
import os
from threading import Lock
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .decision import DecisionModel, GeminiDecisionModel
from .review import ChatModel, NoRedirect, Statistics

PROVIDERS = (
    "statistics",
    "ollama",
    "openai",
    "anthropic",
    "compatible",
    "gemini",
    "jev",
)
CREDENTIALS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "jev": "TYPESAFE_API_KEY",
}


class ScoredModel:
    """Adapt a local classifier returning the estimated probability of concern."""

    def __init__(self, predict, *, threshold=0.85):
        if (
            not callable(predict)
            or type(threshold) not in (float, int)
            or not 0.5 < threshold <= 1
        ):
            raise ValueError(
                "Use a predictor and a confidence threshold above 0.5 and at most 1"
            )
        self.predict = predict
        self.threshold = threshold

    def analyze(self, signals, prompt):
        score = self.predict(signals)
        if type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError("Invalid probability")
        if score >= self.threshold:
            return "suspicious"
        return "normal" if 1 - score >= self.threshold else "uncertain"


class Budgeted:
    """Process-local reservations, including attempts that time out. Never retries."""

    def __init__(self, reviewer, *, calls, cost_per_call=0, budget=0):
        if type(calls) is not int or not 0 <= calls <= 100000:
            raise ValueError("Expected a nonnegative call allowance up to 100000")
        if any(
            type(n) not in (int, float) or not math.isfinite(n) or n < 0
            for n in (cost_per_call, budget)
        ):
            raise ValueError("Budget and cost per call must be nonnegative")
        if budget and not cost_per_call:
            raise ValueError("Budget requires a conservative cost per call")
        self.reviewer, self.calls, self.cost, self.budget = (
            reviewer,
            calls,
            cost_per_call,
            budget,
        )
        self.used = 0
        self._lock = Lock()
        self.remote_required = isinstance(reviewer, ChatModel) or getattr(
            reviewer, "remote_required", False
        )

    def analyze(self, signals, prompt):
        with self._lock:
            if self.used >= self.calls or (
                self.cost and (self.used + 1) * self.cost > self.budget
            ):
                raise RuntimeError("Review budget exhausted")
            self.used += 1
        return self.reviewer.analyze(signals, prompt)


class Claude:
    remote_required = True

    def __init__(self, model, *, max_tokens, timeout):
        self.model, self.max_tokens, self.timeout = model, max_tokens, timeout

    def analyze(self, signals, prompt):
        result = self.generate(
            signals,
            prompt
            + ' Return JSON only with a single "label" key. Use normal, suspicious or uncertain.',
        )
        if (
            type(result) is not dict
            or set(result) != {"label"}
            or result["label"] not in ("normal", "suspicious", "uncertain")
        ):
            raise ValueError("Invalid response")
        return result["label"]

    def generate(self, signals, prompt, schema=None):
        req = Request(
            "https://api.anthropic.com/v1/messages",
            headers={
                "Content-Type": "application/json",
                "anthropic-version": "2023-06-01",
                "x-api-key": os.environ["ANTHROPIC_API_KEY"],
            },
            data=json.dumps(
                {
                    "model": self.model,
                    "max_tokens": self.max_tokens,
                    "system": prompt,
                    "messages": [
                        {
                            "role": "user",
                            "content": json.dumps(signals, allow_nan=False),
                        }
                    ],
                }
            ).encode(),
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            req, timeout=self.timeout
        ) as response:
            raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("Oversized response")
        answer = json.loads(raw)
        if answer.get("stop_reason") != "end_turn":
            raise ValueError("Incomplete response")
        parts = [v["text"] for v in answer["content"] if v["type"] == "text"]
        if len(parts) != 1:
            raise ValueError("Expected one response")
        return json.loads(parts[0])


def create_reviewer(
    provider="statistics", *, model=None, local_only=True, max_tokens=256, timeout=8
):
    """Return a model to use in Stage. Network clients always require remote projection."""
    if provider not in PROVIDERS or type(local_only) is not bool:
        raise ValueError("Unknown reviewer or invalid local_only")
    if type(max_tokens) is not int or not 1 <= max_tokens <= 4096:
        raise ValueError("Expected 1 to 4096 output tokens")
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError("Expected a positive timeout up to 60 seconds")
    if provider == "statistics":
        return Statistics()
    if local_only and provider != "ollama":
        raise ValueError("Hosted providers require local_only=False")
    if provider in CREDENTIALS and not os.getenv(CREDENTIALS[provider]):
        raise ValueError("Missing " + CREDENTIALS[provider])
    if provider == "jev":
        return DecisionModel(timeout=timeout)
    if provider == "gemini":
        return GeminiDecisionModel(timeout=timeout)
    if model is None:
        model = os.getenv("PAXARC_MODEL")
    if not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise ValueError("Specify a model ID")
    if provider == "anthropic":
        return Claude(model, max_tokens=max_tokens, timeout=timeout)
    if provider == "ollama":
        url = os.getenv("PAXARC_OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
        parsed = urlsplit(url)
        if (
            parsed.hostname not in ("127.0.0.1", "::1")
            or parsed.path != "/api/chat"
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Ollama requires a loopback /api/chat endpoint")
        if model.strip().lower().endswith(("-cloud", ":cloud")):
            raise ValueError("Use an installed local model")
        key = None
    elif provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        key = os.environ["OPENAI_API_KEY"]
    else:
        url = os.getenv("PAXARC_COMPATIBLE_URL", "")
        if urlsplit(url).scheme != "https":
            raise ValueError(
                "Set PAXARC_COMPATIBLE_URL to a trusted HTTPS chat endpoint"
            )
        key = os.getenv("PAXARC_COMPATIBLE_KEY")
    return ChatModel(
        url,
        model,
        ollama=provider == "ollama",
        token=key,
        max_tokens=max_tokens,
        openai=provider == "openai",
        timeout=timeout,
    )
