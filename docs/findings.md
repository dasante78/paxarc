# Advisory findings v1.0

Use a `Finding` to report what one source observed. The record cannot change
request handling, authorize access, or send a notification.

```python
from paxarc.findings import Finding, summarize

local = Finding("0", "guard", "normal")
offline = Finding("2", "local_model", "unavailable", ("timeout",), recommendation="review")
assert Finding.from_dict(offline.to_dict()) == offline
assert summarize([local, offline]) == "uncertain"
```

A JSON object requires `schema_version` equal to `"1.0"`, `layer` (a string from
`0`, `1`, `1.5`, `2`, `3`, `4`), `source` and `label`. Unknown fields and versions
raise `ValueError`. Optional fields have these defaults.

| Field | Default | Accepted values |
| --- | --- | --- |
| evidence | empty array | Up to 16 identifiers, supplied as a tuple in Python |
| score | null | Finite number from 0 to 1 inclusive, interpreted by its producer |
| recommendation | none | none, review, notify |

Use stable identifiers for source and evidence. Each starts with an ASCII
letter or digit and can contain letters, digits, dots, underscores and hyphens
up to 64 ASCII characters. Keep raw input, secrets and personal data out of
these codes. Syntax validation cannot guarantee redaction.

## Reading the summary

Any `suspicious` label takes priority. Otherwise, `uncertain`, `unavailable`
or `skipped` makes the summary `uncertain`. Only a nonempty set of all
`normal` findings yields `normal`. Empty input yields `unavailable`.

Report each expected source explicitly, using `skipped` for an intentional
omission and `unavailable` for a failed check. The summary cannot detect
silent omissions. It ignores recommendations and scores because producers
can use different scales. Keep individual records for review.
