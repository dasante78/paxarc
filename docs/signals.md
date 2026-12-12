# Application signals

Use small facts computed by trusted application code. For example, a billing service can supply a plan category and a count of recent refunds. Keep authentication material, personal identifiers, request bodies and free-form user content out of signals. The name filter cannot detect a secret stored under an innocent name.

```python
from paxarc.signals import Signal, SignalSchema

schema = SignalSchema((
    Signal("verified", "bool"),
    Signal("refund_count", "int", ("local", "log")),
    Signal("tier", "str", ("local", "remote")),
))
values = {"verified": False, "refund_count": 2, "tier": "basic"}
assert schema.project(values, "local") == values
assert schema.project(values, "log") == {"refund_count": 2}
assert schema.project(values, "remote") == {"tier": "basic"}
assert SignalSchema.from_dict(schema.to_dict()) == schema
```

Use `project` at each boundary. It checks every supplied field, including fields hidden from that destination. It returns a new dictionary and performs no logging or network I/O. `validate` returns a copy of **all** supplied fields for use inside trusted code. Passing that copy to a sink bypasses destination filtering.

## Configuration and limits

`from_dict` takes a list of objects with required `name` and `kind` and optional `destinations`. Unknown keys fail. Configuration contains only data. `to_dict` returns fresh lists with defaults filled in. Python constructors use frozen definitions and tuples so permissions stay fixed.

- Omitted destinations grant only `local`. An explicit list replaces the default. Include one or more distinct entries from `local`, `log` and `remote`.
- A schema accepts up to 32 distinct fields to bound per-request work. All are optional. Omit unavailable facts. Missing values stay absent. An empty schema accepts only an empty dictionary.
- Names match `[a-z][a-z0-9_]{0,63}`. Core names reserved against collisions are `schema_version`, `signals`, `requests`, `failures`, `status`, `sensitive`, `window`, `actor`, `route`, `path`, `reason`, `action`, `timestamp` and `retry`. The [name filter](../paxarc/signals.py) also rejects common credential names, including names containing `token`, `password` or `api_key`.
- Supply a plain dictionary of exact built-in types. No coercion, nulls, subclasses or nested values. Invalid definitions, destinations, keys or values raise `ValueError` without echoing input.

| Kind | Accepted values |
| --- | --- |
| `bool` | True or False |
| `int` | Integers from −(2⁵³ − 1) through 2⁵³ − 1 for exact JSON number interoperability |
| `float` | Finite floating-point numbers for JSON encoding |
| `str` | Up to 128 printable characters, including the empty string, to bound size and exclude line breaks |
