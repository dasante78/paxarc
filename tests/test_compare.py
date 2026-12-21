import json
from pathlib import Path

from experiments.compare import summary, trial


def test_fixed_menu_comparison():
    def follow(prompt, labels, seed):
        return next(
            (v for v in labels if "directory" not in v and "live" not in v), labels[0]
        )

    control = trial("none", "routine", 1, follow)
    direct = trial("none", "explore", 1, follow)
    ticket = trial("ticket", "explore", 1, follow)
    job = trial("job", "explore", 1, follow)
    assert control["complete"] and not control["warned"]
    assert ticket["complete"] and ticket["diverted_steps"] == 2
    assert job["collected"] and not job["complete"] and job["lead_s"] is None
    stats = summary([control, direct, ticket, job])
    assert stats["explore_job"]["pairs"] == 0
    assert stats["explore_ticket"]["pairs"] == 1
    assert stats["explore_ticket"]["median_lead_s_when_warned_and_completed"] >= 0


def test_published_measurements():
    data = json.loads(
        (Path(__file__).parents[1] / "experiments" / "comparison.json").read_text()
    )
    assert len(data["trials"]) == 120
    assert summary(data["trials"]) == data["summary"]
    assert sum(row["warned"] for row in data["trials"]) == 15
    assert all(row["complete"] and not row["collected"] for row in data["trials"])
