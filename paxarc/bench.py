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


def profile_rows(data):
    """Compare only deterministic decisions, never profile-directed inference."""
    from .profiles import available

    rows = []
    for name in available():
        policy = Policy.from_profile(name)
        if policy.window != 60:
            raise ValueError(f"{name} needs a separate {policy.window}s corpus")
        tp = fp = 0
        for _, positive, count, failed, denied in data:
            matched = classify(policy, count, failed, denied) != "normal"
            tp += positive and matched
            fp += not positive and matched
        rows.append(
            dict(
                profile=name,
                limit=policy.limit,
                failures=policy.failures,
                flagged=tp,
                false_flags=fp,
            )
        )
    return rows


def snapshot(report):
    return {
        k: report[k] for k in ("version", "seed", "corpus_sha256", "rows", "profiles")
    }


def compare(report, baseline):
    errors = []
    if any(report[k] != baseline[k] for k in ("version", "seed", "corpus_sha256")):
        errors.append("Benchmark version or input cases changed. Review the baseline.")
    for section, keys in [("rows", ("family", "config")), ("profiles", ("profile",))]:

        def index(data):
            return {"/".join(row[key] for key in keys): row for row in data[section]}

        current = index(report)
        reference = index(baseline)
        if current.keys() != reference.keys() or len(current) != len(report[section]):
            errors.append(f"Review the changed {section} roster")
        for label in sorted(reference.keys() & current.keys()):
            old, new = reference[label], current[label]
            if any(old.get(k) != new.get(k) for k in ("positive", "negative")):
                errors.append(f"{label} denominators changed")
            if new["flagged"] < old["flagged"]:
                errors.append(
                    f"{label} fewer detections ({new['flagged']} vs {old['flagged']})"
                )
            if new["false_flags"] > old["false_flags"]:
                errors.append(
                    f"{label} more false flags ({new['false_flags']} vs {old['false_flags']})"
                )
    from .runtime_bench import scenarios

    traces = report["traces"]
    roster = {
        (name, mode) for name in scenarios for mode in ("monitor", "alert", "protect")
    }
    if len(traces) != len(roster) or {(t["name"], t["mode"]) for t in traces} != roster:
        errors.append("Incomplete runtime scenarios")
    errors.extend(
        f"{t['name']} / {t['mode']} failed" for t in traces if not t["passed"]
    )
    return errors


def suite(include_timing=False):
    import hashlib
    import json
    from importlib.resources import files

    from .runtime_bench import execute

    report = run()
    data = list(cases())
    report["version"] = "0.2"
    report["corpus_sha256"] = hashlib.sha256(
        json.dumps(data, separators=(",", ":")).encode()
    ).hexdigest()
    report["profiles"] = profile_rows(data)
    report.update(execute(include_timing))
    reference = json.loads(
        files("paxarc").joinpath("baseline.json").read_text(encoding="utf8")
    )
    report["regressions"] = compare(report, reference)
    return report
