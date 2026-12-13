"""Operator-requested advisory reviews and minimized incident reports."""

import html
import json
import os
from collections import Counter
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .engine import Event
from .pipeline import Pipeline, Stage
from .providers import Budgeted, create_reviewer
from .review import NoRedirect

PROMPT = (
    "Classify the supplied web request counts for operator review. "
    "Use uncertain when context is insufficient. Never grant access or propose an action."
)


def make_pipeline(settings):
    provider = settings.provider
    model = create_reviewer(
        provider,
        model=settings.model,
        local_only=settings.local_only,
        timeout=settings.timeout,
        max_tokens=settings.max_tokens,
    )
    layer = {"statistics": "1", "jev": "1.5", "gemini": "1.5"}.get(provider, "2")
    bounded = Budgeted(
        model,
        calls=settings.calls,
        cost_per_call=settings.cost_per_call,
        budget=settings.budget,
    )
    return Pipeline(
        (
            Stage(
                layer,
                provider,
                bounded,
                destination="local" if provider == "statistics" else "remote",
                prompt=PROMPT,
            ),
        ),
        timeout=settings.timeout,
        max_calls=1,
    )


async def review_events(defense, events, pipeline, *, propose=False):
    """Review only the selected, retained rows. Do not send identifiers or routes."""
    results = []
    for row in events:
        event = Event(
            0,
            "",
            "*",
            row["status"],
            row["requests"],
            row["failures"],
            row["reason"],
            row["action"],
        )
        findings = await pipeline.run(event, window=row["window"])
        result = {
            "id": row["id"],
            "reviewer": findings[-1].source,
            "label": findings[-1].label,
        }
        if propose and findings[-1].label == "suspicious":
            defense.recommend(row["id"], findings)
        results.append(result)
    return results


def snapshot(events, incidents, reviews):
    """Explicit allowlist for reports, including webhook and assistant exports."""

    def counts(values, allowed):
        return dict(
            sorted(Counter(v if v in allowed else "other" for v in values).items())
        )

    actions = counts(
        (e["action"] for e in events), {"allow", "block", "flag", "would_block"}
    )
    states = counts(
        (i["state"] for i in incidents),
        {"pending", "observed", "active", "expired", "rolled_back", "rejected"},
    )
    labels = counts(
        (r["label"] for r in reviews),
        {"normal", "suspicious", "uncertain", "unavailable", "skipped"},
    )
    by_id = {e["id"]: e for e in events}
    late = sum(
        1
        for r in reviews
        if r["label"] == "suspicious" and 200 <= by_id[r["id"]]["status"] < 300
    )
    recommendations = []
    if late:
        recommendations.append(
            "Review flagged successes against the application's permission records. Check the operation's scope before changing a limit."
        )
    if states.get("pending"):
        recommendations.append(
            "Preview each pending restriction and check which legitimate requests would have been interrupted."
        )
    if actions.get("would_block"):
        recommendations.append(
            "Compare Preview decisions with expected outcomes before enabling enforcement."
        )
    if labels.get("unavailable") or labels.get("uncertain"):
        recommendations.append(
            "Check provider settings, timeouts and budgets. Missing reviews do not mean activity was safe."
        )
    if not reviews:
        recommendations.append(
            "No reviewer ran in this report. Include successful events in a separate review to check for missed patterns."
        )
    if not recommendations:
        recommendations.append(
            "Compare the next window with this one. A quiet sample cannot establish that a workflow is safe."
        )
    return {
        "events_sampled": len(events),
        "actions": actions,
        "incidents_sampled": len(incidents),
        "incident_states": states,
        "reviews": labels,
        "flagged_successes": late,
        "next_steps": recommendations,
    }


def markdown(report):
    rows = [
        "# Paxarc incident summary",
        "",
        f"Sampled {report['events_sampled']} requests and {report['incidents_sampled']} recent incidents independently.",
        "A flagged success needs investigation. It does not prove misuse.",
        "",
    ]
    for field, label in (
        ("actions", "Request outcomes"),
        ("incident_states", "Incidents"),
        ("reviews", "Review findings"),
    ):
        rows.extend(["## " + label, ""])
        rows.extend(
            [f"- {k.replace('_', ' ')} — {v}" for k, v in report[field].items()]
            or ["No entries."]
        )
        rows.append("")
    rows.extend(
        [
            f"Successful responses flagged later — {report['flagged_successes']}",
            "",
            "## Suggested checks",
            "",
            *["- " + line for line in report["next_steps"]],
        ]
    )
    return "\n".join(rows)


def dashboard(report):
    cards = "".join(
        f"<article><strong>{report[key]}</strong>{title}</article>"
        for key, title in (
            ("events_sampled", "Requests sampled"),
            ("incidents_sampled", "Incidents sampled"),
            ("flagged_successes", "Flagged successes"),
        )
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Paxarc · Incident summary</title>
<style>body{{font:17px/1.5 system-ui;margin:6vh auto;padding:0 5%;max-width:940px;color:#19243a}}
section{{display:flex;gap:14px;flex-wrap:wrap}}article{{background:#edf3ff;flex:1;min-width:130px;border-radius:14px;padding:20px}}
strong{{display:block;color:#234fff;font-size:38px}}pre{{white-space:pre-wrap;font:inherit}}</style>
<h1>Paxarc · Local snapshot</h1><section>{cards}</section><pre>{html.escape(markdown(report))}</pre></html>"""


def notify(report):
    url = os.getenv("PAXARC_WEBHOOK_URL", "")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.fragment
    ):
        raise ValueError("Set PAXARC_WEBHOOK_URL to a trusted HTTPS destination")
    req = Request(
        url,
        data=json.dumps(report).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            req, timeout=5
        ) as response:
            if not 200 <= response.status < 300:
                raise ValueError
    except Exception:  # noqa: BLE001 - avoid disclosing private webhook URLs
        raise ValueError("Webhook delivery failed") from None
