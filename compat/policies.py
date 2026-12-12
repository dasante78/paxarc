"""Emit the synthetic workload together with Python ASGI reference results."""

import json
from dataclasses import asdict

from paxarc.compare import cases, matrix

if __name__ == "__main__":
    print(json.dumps({"workload": [asdict(c) for c in cases()], "report": matrix()}))
