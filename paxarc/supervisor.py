"""Durable, grouped incident reviews. Generated text never enters the policy parser."""

import json
import secrets
import threading
from contextlib import suppress

from .adaptive import _one
from .durable import _bounded
from .providers import create_reviewer

LABELS = ("normal", "suspicious", "uncertain")
ACTIONS = ("observe", "hold", "limit")
SCHEMA = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": list(LABELS)},
        "severity": {"type": "string", "enum": ["low", "medium", "high"]},
        "explanation": {"type": "string", "maxLength": 400},
        "recommendation": {"type": "string", "enum": list(ACTIONS)},
        "cap": {"type": "integer", "minimum": 0, "maximum": 100000},
    },
    "required": ["label", "severity", "explanation", "recommendation", "cap"],
    "additionalProperties": False,
}
PROMPT = """Review one fictional or minimized aggregate window of web activity.
Return only a JSON object with label (normal, suspicious, uncertain), severity
(low, medium, high), explanation (one short factual sentence in plain English
with evidence and possible benign context), recommendation (observe, hold, limit)
and cap (positive request count below attempts for limit, otherwise 0).
Keep normal or uncertain cases at observe. Only suggest hold or limit on a
suspicious window with successes. A past success is not proof of abuse.
Do not give instructions, links or code. Never grant access."""


def _validate(result, facts):
    if type(result) is not dict or set(result) != set(SCHEMA["properties"]):
        raise ValueError("Unexpected analysis fields")
    label, action, cap = result["label"], result["recommendation"], result["cap"]
    sentence = result["explanation"]
    if (
        label not in LABELS
        or action not in ACTIONS
        or result["severity"] not in ("low", "medium", "high")
        or type(sentence) is not str
        or not 1 <= len(sentence.strip()) <= 400
        or not sentence.isprintable()
        or any(mark in sentence for mark in ("<", ">", "http:", "https:"))
        or type(cap) is not int
        or not 0 <= cap <= 100000
    ):
        raise ValueError("Invalid analysis")
    if action != "observe" and (label != "suspicious" or not facts["successes"]):
        raise ValueError("Suggestion is inconsistent with evidence")
    if (
        action == "limit"
        and not 0 < cap < facts["attempts"]
        or action != "limit"
        and cap
    ):
        raise ValueError("Invalid proposed cap")
    return result


def _evidence(db, row, window):
    # Numerical fields only. Never send operation names, scopes, paths, custom
    # fields, raw events or model-generated text back to a provider.
    facts = _one(
        db,
        """SELECT count(*) AS attempts, count(CASE WHEN status BETWEEN 200 AND 299 THEN 1 END) AS successes,
        count(CASE WHEN status IN (401,403) THEN 1 END) AS denials,
        count(CASE WHEN action='block' THEN 1 END) AS blocks,
        count(CASE WHEN reason IN ('live_flag','live_shadow') THEN 1 END) AS flags
        FROM events WHERE scope=? AND start=? AND id<=?""",
        (row["scope"], row["start"], row["id"]),
    )
    stats = _one(
        db,
        """SELECT count(*) AS samples, avg(successes) AS average FROM
        (SELECT successes FROM counters WHERE scope=? AND start<? ORDER BY start DESC LIMIT 10)""",
        (row["scope"], row["start"]),
    )
    return {
        **facts,
        "window_seconds": window,
        "prior_windows": stats["samples"],
        "average_successes": round(stats["average"] or 0, 2),
    }


def _claim(store, provider):
    with store._transaction() as (db, now):
        db.execute(
            """UPDATE analyses SET label='unavailable',lease=NULL,explanation='Review lease expired.'
            WHERE label='pending' AND until<=? AND attempts>=3""",
            (now,),
        )
        row = db.execute(
            """SELECT e.* FROM events e LEFT JOIN analyses a ON e.id=a.event_id
          WHERE e.timestamp>? AND (a.event_id IS NULL OR
            (a.label IN ('pending','unavailable') AND a.until<=? AND a.attempts<3))
          AND NOT EXISTS(SELECT 1 FROM events newer WHERE newer.scope=e.scope AND newer.start=e.start AND newer.id>e.id)
          ORDER BY e.id LIMIT 1""",
            (now - min(store.retention, 3600), now),
        ).fetchone()
        if row is None:
            return None
        key = secrets.token_hex(16)
        facts = _evidence(db, row, store.window)
        db.execute(
            """INSERT INTO analyses(event_id,created,lease,until,attempts,provider,label,evidence)
          VALUES(?,?,?,?,1,?,'pending',?) ON CONFLICT(event_id) DO UPDATE SET
          lease=excluded.lease,until=excluded.until,attempts=attempts+1,provider=excluded.provider,
          label='pending',explanation=NULL""",
            (row["id"], now, key, now + 120, provider, json.dumps(facts)),
        )
        return dict(row), key, facts


def _complete(store, claim, result, propose):
    row, key, facts = claim
    with store._transaction() as (db, now):
        locked = db.execute(
            "SELECT attempts FROM analyses WHERE event_id=? AND lease=? AND until>?",
            (row["id"], key, now),
        ).fetchone()
        if not locked:
            return
        match = db.execute(
            "SELECT id FROM incidents WHERE scope=? AND start=?",
            (row["scope"], row["start"]),
        ).fetchone()
        incident = match[0] if match else None
        action = result["recommendation"]
        # Only operator-enabled proposals can create a pending incident. A
        # separate deterministic volume trigger owns any automatic activation.
        if (
            not incident
            and propose
            and action != "observe"
            and row["action"] != "block"
            and now - row["timestamp"] < min(store.retention, 3600)
            and db.execute("SELECT 1 FROM events WHERE id=?", (row["id"],)).fetchone()
            and not db.execute(
                "SELECT 1 FROM incidents WHERE scope=? AND state='active'",
                (row["scope"],),
            ).fetchone()
        ):
            incident = store._propose(
                db,
                now,
                row,
                row["id"],
                facts["successes"],
                facts["average_successes"],
                "review",
            )["id"]
        db.execute(
            """UPDATE analyses SET label=?,severity=?,explanation=?,recommendation=?,cap=?,
          lease=NULL,until=?,incident_id=? WHERE event_id=?""",
            (
                result["label"],
                result["severity"],
                result["explanation"],
                action,
                result["cap"] or None,
                now + 30 * locked[0],
                incident,
                row["id"],
            ),
        )


def analyses(store, limit=50):
    with store._transaction() as (db, _):
        rows = db.execute(
            """SELECT event_id,created,attempts,provider,label,severity,explanation,recommendation,cap,incident_id,evidence
         FROM analyses ORDER BY event_id DESC LIMIT ?""",
            (_bounded(limit, 1000),),
        )
        return [dict(r, evidence=json.loads(r["evidence"])) for r in rows]


def _classify(provider, model, facts):
    if hasattr(model, "generate"):
        return _validate(model.generate(facts, PROMPT, SCHEMA), facts)
    count = facts["successes"]
    avg = facts["average_successes"]
    if provider == "statistics":
        unusual = facts["prior_windows"] >= 3 and count >= 3 and count > 3 * avg
        flagged = (
            unusual
            or facts["flags"]
            or facts["denials"] >= 5
            or facts["attempts"] >= 85
        )
        label = "suspicious" if flagged else "normal"
    else:
        label = model.analyze(
            facts,
            "Classify grouped request counts for review. Use uncertain when context is insufficient.",
        )
    suspicious = label == "suspicious"
    action = "observe"
    if suspicious and count:
        action = "limit" if facts["attempts"] > 1 else "hold"
    return _validate(
        {
            "label": label,
            "severity": "high"
            if suspicious and count
            else "medium"
            if label != "normal"
            else "low",
            "recommendation": action,
            "cap": min(facts["attempts"] - 1, max(1, round(avg)))
            if action == "limit"
            else 0,
            "explanation": f"{count} successful responses from {facts['attempts']} attempts, {facts['denials']} denials and {facts['flags']} live flags. Prior mean {avg} across {facts['prior_windows']} windows. Check for a scheduled job.",
        },
        facts,
    )


class Supervisor:
    """One serial, resumable worker. The configured allowance is per instance."""

    def __init__(self, store, settings, *, propose=False):
        self.store, self.settings, self.propose = store, settings, propose
        self.model = create_reviewer(
            settings.provider,
            model=settings.model,
            local_only=settings.local_only,
            max_tokens=settings.max_tokens,
            timeout=settings.timeout,
        )
        self.remaining = settings.calls
        if settings.budget:
            self.remaining = min(
                self.remaining, settings.budget // settings.cost_per_call
            )
        self.allowance = self.remaining
        self._slot = threading.Lock()
        self._poll_lock = threading.Lock()

    def _review(self, facts):
        # Bound waiting even if a provider ignores its transport timeout.
        if self.settings.provider == "statistics":
            return _classify("statistics", self.model, facts)
        if not self._slot.acquire(blocking=False):
            return None
        done = threading.Event()
        answer = []

        def work():
            try:
                with suppress(Exception):
                    answer.append(_classify(self.settings.provider, self.model, facts))
            finally:
                self._slot.release()
                done.set()

        threading.Thread(target=work, daemon=True).start()
        if done.wait(self.settings.timeout) and answer:
            return answer[0]
        return None

    def poll(self, limit=10):
        with self._poll_lock:
            return self._poll(limit)

    def _poll(self, limit):
        counts = {"reviewed": 0, "unavailable": 0, "suspicious": 0}
        for _ in range(_bounded(limit, 1000)):
            if not self.remaining or self._slot.locked():
                break
            claim = _claim(self.store, self.settings.provider)
            if claim is None:
                break
            self.remaining -= 1
            result = self._review(claim[2])
            if result is None:
                result = {
                    "label": "unavailable",
                    "severity": "unknown",
                    "recommendation": "observe",
                    "cap": 0,
                    "explanation": "No valid review. Check the model, timeout and remaining budget.",
                }
            _complete(self.store, claim, result, self.propose)
            counts["reviewed"] += 1
            if result["label"] in ("suspicious", "unavailable"):
                counts[result["label"]] += 1
            if result["label"] == "unavailable":
                break
        return {**counts, "remaining": self.remaining}
