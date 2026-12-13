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

## Choosing limits and optional review

| Display name | Stable ID | Requests in 60 s | Access failures in 60 s | Optional review |
| --- | --- | ---: | ---: | --- |
| Default limits | rules-only | 120 | 5 | Off |
| Stricter limits | fastapi-saas | 100 | 4 | Chat model |
| High-volume limits | api-service | 300 | 8 | Statistical check |
| 30-request limit | ai-application | 30 | 4 | Second opinion if unsure |
| 90-request limit | cpu-light | 90 | 5 | Statistical check |
| Default limits with AI review | local-fast | 120 | 5 | Chat model |
| Default limits with a second opinion | hybrid | 120 | 5 | Second opinion if unsure |
| 80-request limit with reasoning model review | local-reasoning | 80 | 4 | Reasoning model |

Use the ID in commands and saved files. For example, fastapi-saas works across frameworks. Policy.from_profile reads only the request limit, access failure limit and counting period. Specify separate paths in application code. An access failure is a 401 or 403 from the application. Reaching the limit affects the next request in the same period.

Preview (monitor) lets the app respond. Log warnings (alert) also writes warnings. Enforce (protect) can stop matching requests. Optional reviewers run separately and cannot change the response.
