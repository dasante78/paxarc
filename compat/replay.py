"""Replay a downloaded review recipe locally. No provider access or real events."""

import argparse
import asyncio
import json
from pathlib import Path

from paxarc import Event, Reviewer, Signal, SignalSchema, Statistics, load_recipe


class Schedule:
    def analyze(self, signals, prompt):
        return "normal" if signals["scheduled_batch"] else "uncertain"


class ExampleReasoning:
    """A fixed test answer. Replace only in a trusted application registry."""

    def analyze(self, signals, prompt):
        return "suspicious"


SCENARIOS = (
    ("Scheduled batch", 90, True),
    ("Unexpected burst", 90, False),
    ("Ordinary activity", 4, False),
)
BASE = json.loads(Path(__file__).with_name("recipe.json").read_text())
DEEP = {"layer": "3", "source": "second_opinion", "when": "uncertain"}


async def replay(recipe):
    stack = load_recipe(
        recipe,
        {
            "volume": Reviewer("1", Statistics()),
            "schedule": Reviewer("1.5", Schedule()),
            "second_opinion": Reviewer("3", ExampleReasoning()),
        },
    )
    schema = SignalSchema((Signal("scheduled_batch", "bool"),))
    results = []
    for name, count, scheduled in SCENARIOS:
        event = Event(0, "sample", "*", 200, count, 0, "normal", "allow")
        findings = await stack.run(
            event, schema=schema, values={"scheduled_batch": scheduled}
        )
        results.append(
            {
                "name": name,
                "requests": count,
                "scheduled": scheduled,
                "findings": [f.to_dict() for f in findings],
            }
        )
    return results


async def examples():
    result = []
    for strategy in ("cascade", "parallel"):
        for order in ("volume", "schedule"):
            for budget in range(4):
                stages = BASE["stages"] if order == "volume" else BASE["stages"][::-1]
                recipe = {
                    **BASE,
                    "strategy": strategy,
                    "max_calls": budget,
                    "stages": [*stages, DEEP],
                }
                result.append({"recipe": recipe, "cases": await replay(recipe)})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument(
        "--all", action="store_true", help="Generate all website examples"
    )
    args = parser.parse_args()
    if args.all:
        if args.file:
            parser.error("Choose either --all or a recipe path")
        print(json.dumps(asyncio.run(examples())))
    else:
        data = json.loads(args.file.read_text()) if args.file else BASE
        print(json.dumps(asyncio.run(replay(data)), indent=2))
