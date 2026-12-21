"""Local operator command. Never expose a test route."""

import argparse
import http.client
import os
import sys

from .alerts import Alerts
from .decoy import recovery_notice


def main():
    parser = argparse.ArgumentParser(prog="python -m paxarc")
    parser.add_argument("command", choices=["test-alert"])
    parser.add_argument("--require-webhook", action="store_true")
    args = parser.parse_args()
    try:
        path = os.getenv("PAXARC_PATH") or "/alert-test"
        recovery_notice(path)
        sink = Alerts(
            os.getenv("PAXARC_SERVICE") or "paxarc-test",
            path,
            os.getenv("PAXARC_WEBHOOK") or None,
        )
        status = sink.check()
    except (OSError, ValueError, http.client.HTTPException):
        print(
            "Alert test failed. Check server settings and HTTPS connectivity.",
            file=sys.stderr,
        )
        return 1
    if status is None:
        print("Local log only. PAXARC_WEBHOOK is unset.")
        return int(args.require_webhook)
    if not 200 <= status < 300:
        print(f"Webhook rejected test (HTTP {status}).", file=sys.stderr)
        return 1
    print(
        f"Webhook accepted test (HTTP {status}). Confirm the event ID at the destination."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
