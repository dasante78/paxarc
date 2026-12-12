"""Optional System 1.5 reviewer using TypeSafe's hosted Jev model."""

import json
import os
from dataclasses import dataclass
from urllib.request import ProxyHandler, Request, build_opener

from .review import NoRedirect

CRITERIA = {
    "normal": "The signals are consistent with ordinary use.",
    "suspicious": "The pattern warrants operator review.",
    "uncertain": "The signals are insufficient or conflicting.",
}


@dataclass(frozen=True, slots=True)
class DecisionModel:
    """Submit already projected remote signals as one fixed-choice question."""

    remote_required = True
    timeout: float = 1.0

    def __post_init__(self):
        if type(self.timeout) not in (float, int) or not 0 < self.timeout <= 60:
            raise ValueError("Expected a positive timeout of at most 60 seconds")

    def analyze(self, signals: dict, prompt: str) -> str:
        try:
            from typesafe_sdk import Choice, RetryPolicy, TypeSafeClient
        except ImportError as exc:
            raise RuntimeError("Install paxarc[decision] to use Jev") from exc

        criteria = CRITERIA.copy()
        question = Choice(instructions=prompt, criteria=criteria)
        with TypeSafeClient(
            base_url="https://api.typesafe.ai",
            model="jev-latest",
            timeout=self.timeout,
            retry=RetryPolicy(max_retries=0),
        ) as client:
            response = client.system_one(state=signals, questions={"label": question})

        label = response.choices["label"].choice
        if type(label) is not str or label not in criteria:
            raise ValueError("Unexpected decision label")
        return label


@dataclass(frozen=True, slots=True)
class GeminiDecisionModel:
    """Google Decisions fixed-choice adapter. Only enabled by explicit configuration."""

    timeout: float = 2.0
    remote_required = True

    def __post_init__(self):
        if type(self.timeout) not in (float, int) or not 0 < self.timeout <= 60:
            raise ValueError("Expected a positive timeout of at most 60 seconds")

    def analyze(self, signals: dict, prompt: str) -> str:
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("Set GEMINI_API_KEY to use Gemini Decisions")
        body = {
            "model": "gemini-decision-1",
            "input": json.dumps(signals, allow_nan=False),
            "questions": {
                "label": {
                    "type": "choice",
                    "instructions": prompt,
                    "criteria": CRITERIA,
                }
            },
        }
        request = Request(
            "https://generativelanguage.googleapis.com/v1beta/decisions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": key},
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            request, timeout=self.timeout
        ) as response:
            raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("Oversized decision response")
        answer = json.loads(raw)["answers"]["label"]
        if answer.get("type") != "choice" or answer.get("choice") not in CRITERIA:
            raise ValueError("Unexpected decision response")
        return answer["choice"]
