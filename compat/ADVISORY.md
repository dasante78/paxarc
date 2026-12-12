# Advisory compatibility

Local work on top of `6b3f863`, 2026-12-12. The two test runners read the same
handwritten [fixture](advisory.json). Neither SDK generates the expected answers.
The 12 scenarios exercise advisory review after a guard event, separately from
the [middleware replay](README.md) and [routing experiment](../benchmarks/routing.md).

## Reproduce from the engine checkout

```sh
python -m pytest -q tests/test_advisory_parity.py
node --test sdk/js/test/advisory.test.js
```

The fixtures use synthetic inputs and local stubs, including for stages with
remote permission. No service, credential or network access is needed.

## Fixture version 1

Both runners validate the same three signal projections and three valid
version 1.0 findings. They reject eight malformed signal definitions, ten
invalid sets of values and eleven malformed findings. Every projection must
reject invalid values, even when the destination cannot see the offending field.

For each entry in `cases`, merge the event overrides into the shared event.
Pass the shared values, schema and window to a fresh pipeline. A stage's
`reply` supplies its fake model result. The special value `$error` raises
a synthetic exception. The models record and then mutate their inputs to
exercise isolation between calls.

- Compare each ordered finding in `expect` after filling in `findings.defaults`.
  The guard comes first. Check the summary and that the event action is unchanged.
- Each source in `calls` must run once and receive exactly `core` plus the
  indicated projection. Other sources must receive no calls. Source names
  are unique within a scenario. Parallel dispatch order is unspecified.
- The 12 cases cover guard-only review, separate local and remote inputs,
  disagreement, uncertainty across a skip, persistent flags, invalid replies,
  exceptions, zero budget, reset, unknown reasons, guard-only parallel
  conditions and parallel budget allocation in configuration order.

The fixture covers the JSON subset common to both runtimes. Python distinguishes
integer and float signal types. JavaScript uses one numeric type, so the
shared float example uses a fractional value. Runtime-specific tests cover
timeouts and concurrent capacity. This replay measures neither model quality
nor live provider behavior.

## Recovery checkpoint

On 2026-12-12 both commands passed locally with 14 tests per runtime, including
35 ordered findings and 15 stub calls per replay. Ruff checks passed for the
Python runner. No push or deployment was performed for this checkpoint.
When changing the contract, review the expected JSON by hand and rerun both
commands before updating the documented counts.
