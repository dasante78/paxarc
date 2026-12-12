# Profile format 1.0

One UTF-8 JSON object per file under paxarc/profiles. All fields required. Unknown fields rejected. See rules-only.json and the reference validator in profiles.py.

| Field | Constraint |
|---|---|
| id | lower-case ASCII letters, digits and hyphens, 1–48 characters, match file stem |
| version | string 1.0 |
| title, summary, prompt | plain text, 1–600 characters each |
| window | 1–3600 seconds |
| limit | 1–100000 requests |
| failures | 1–500 unauthorized responses |
| review | none, statistics, fast, reasoning or cascade |

The review field selects an advisory strategy only when review is invoked. Statistics uses the example baseline unless replaced in Python. LLM strategies require separately configured models. Treat every proposed prompt as untrusted text. No profiles require code, credentials or system privileges. Review thresholds against your own traffic before enabling any restriction.
