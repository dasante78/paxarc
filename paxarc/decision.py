"""Optional System 1.5 reviewer using TypeSafe's hosted Jev model."""

from dataclasses import dataclass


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

        criteria = {
            "normal": "The signals are consistent with ordinary use.",
            "suspicious": "The pattern warrants operator review.",
            "uncertain": "The signals are insufficient or conflicting.",
        }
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
