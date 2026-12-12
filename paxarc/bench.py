"""PaxBench 0.1. Synthetic decision replay, no network traffic."""

import random

from .engine import Event, Policy, classify
from .profiles import profile
from .review import Statistics, review


def cases():
    rng = random.Random(27)
    for i in range(1300):
        family = ("documents", "checkout", "api")[i % 3]
        bad = i >= 1000
        count = rng.randint(1, 75)
        failures = rng.randrange(3)
        denied = False
        if bad:
            if family == "documents":
                denied = rng.random() < 0.9
            elif family == "checkout":
                failures = rng.randint(3, 12)
            else:
                count = rng.randint(65, 220)
        elif i % 29 == 0:
            count = rng.randint(80, 140)
        yield family, bad, count, failures, denied


def run():
    rows = []
    policy = Policy()
    baseline = Statistics()
    p = profile("cpu-light")
    for family in ("all", "documents", "checkout", "api"):
        for config in ("Volume only", "Rules + ownership", "Rules + statistics"):
            tp = fp = positives = negatives = 0
            for name, bad, count, failures, denied in cases():
                if family != "all" and family != name:
                    continue
                positives += bad
                negatives += not bad
                flagged = count > policy.limit
                if config != "Volume only":
                    flagged = classify(policy, count, failures, denied) != "normal"
                if config == "Rules + statistics":
                    e = Event(0, "", "*", 0, count, failures, "", "")
                    flagged |= review(e, p, stats=baseline) == "suspicious"
                tp += bad and flagged
                fp += not bad and flagged
            rows.append(
                dict(
                    family=family,
                    config=config,
                    flagged=tp,
                    false_flags=fp,
                    positive=positives,
                    negative=negatives,
                )
            )
    return dict(version="0.1", seed=27, rows=rows)
