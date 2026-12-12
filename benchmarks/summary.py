"""Render a local benchmark report for a commit's GitHub Actions summary."""

import json
import sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text())
traces = data["traces"]
print(
    f"## PaxBench {data['version']} · {sum(t['passed'] for t in traces)}/{len(traces)} runtime checks passed"
)
print(
    "Synthetic snapshots · 300 suspicious and 1,000 legitimate. Profiles use rules only.\n"
)
print("|Configuration|Detected|False flags|\n|---|---:|---:|")
for r in data["rows"] + data["profiles"]:
    if r.get("family", "all") == "all":
        label = r.get("config") or r["profile"]
        print(f"|{label}|{r['flagged']}|{r['false_flags']}|")
if "timing" in data:
    print("\n### Local ASGI call time in µs · informational only")
    print("|Path|p50|p95|p99|\n|---|---:|---:|---:|")
    for name, values in data["timing"]["results"].items():
        print(f"|{name}|{values['p50']}|{values['p95']}|{values['p99']}|")
for issue in data["regressions"]:
    print(f"\n- {issue}")
