# Check requests before the handler

Use a live check when you have enough information to make a decision before returning data. A request first passes through application-supplied denial checks, base limits and any attached shared limits or holds. **A model can never override a denial.** Keep independent authentication and authorization in every application. Use the [background pipeline](pipeline.md) for work that can wait until the response is known.

## Compare shadow and active mode

Install the FastAPI and test dependencies with `python -m pip install '.[fastapi,test]'` in a checkout. The following standalone lesson uses a fictional server-side report size and a deterministic teaching function. There is no network service or model download.

```python
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paxarc import Behavior, Live, Policy, protect
from paxarc.providers import ScoredModel

def demo(shadow):
    app = FastAPI()
    report_size = 250
    served = []

    # In a real application, use your trusted classifier and verified context.
    reviewer = ScoredModel(
        lambda data: 0.98 if data["volume"] > 100 else 0.05,
        threshold=0.90,
    )
    check = Live(
        reviewer,
        behavior=Behavior(),
        volume=lambda scope: report_size,
        shadow=shadow,
        action="throttle",
        retry=30,
    )
    guard = protect(
        app,
        Policy(mode="protect", sensitive=("/report",)),
        live={"/report": check},
    )

    @app.get("/report")
    def report():
        served.append(True)
        return {"rows": report_size}

    @app.get("/health")
    def health():
        return {"ok": True}

    with TestClient(app) as client:
        result = client.get("/report")
        assert check.decisions[-1].label == "suspicious"
        assert bool(served) == shadow
        assert result.status_code == (200 if shadow else 429)
        if not shadow:
            assert result.headers["retry-after"] == "30"
        print(result.status_code, guard.events[-1].reason)
        assert client.get("/health").status_code == 200
        assert check.used == 1
    check.close()

demo(True)
demo(False)
```

Expect `200 live_shadow` followed by `429 live_throttle`. Shadow still runs the model and can incur cost. Use a separate test workspace to isolate any other activity monitoring and automatic volume triggers.

## Attach a guard in application code

`protect(app, mode="monitor", ai="behavior")` uses the process-local statistical check in shadow mode. The same entry point recognizes FastAPI, Starlette and Flask. Use [wrap_asgi or wrap_wsgi](adapters.md) for Django and other server callables. For either entry point, choose one configuration method for each feature.

- Supply `mode` for default rules or pass a [Policy](../PROFILE.md) to set your own limits. A live path map alone does not change base counters.
- Use `ai` for a single default shadow reviewer. Examples include `ai="statistics"` and `ai="ollama", model="qwen2.5:1.5b"`. Alternatively pass `live` as one Live instance for all requests or a mapping keyed by exact decoded paths. Include alternate paths and trailing slashes explicitly. The map covers all HTTP methods on each listed path.
- Add `adaptive="approve"` and a trusted `scope` to enable [scoped monitoring](adaptive.md). This uses `$PAXARC_HOME/defense.sqlite` or `.paxarc/defense.sqlite` by default. Set `directory` to override the location. Existing database settings must match the requested mode. The shorthand can create a new store but never generates or changes a settings file. Run [paxarc setup](operations.md) first to use the operator CLI. With existing settings you can instead pass `**guard_options(scope, sensitive=("/report",))` from `paxarc.settings`.
- `adaptive="observe"` records incidents. `"approve"` requires an operator for holds. `"auto"` can trigger a temporary hold from an explicit volume rule in protect mode. A live decision applies to its own request and cannot change the shared policy.

For this integration, assume your outer authentication layer has already verified an account and tenant, and set both strings in ASGI state before Paxarc runs.

```python
from paxarc import protect

def trusted_scope(request):
    if request["path"] == "/report":
        identity = request["state"]
        return {
            "tenant": identity["tenant"],
            "actor": identity["user"],
            "operation": "report",
        }

guard = protect(
    app, mode="monitor", ai="behavior",
    adaptive="approve", scope=trusted_scope,
)
```

The example reviews every path but only attaches the persistent defense store to the report operation. For actor-specific base rate limits, additionally supply `principal` from verified identity. The [scope hook](adaptive.md) is separate from `principal`. Trusted server-side metadata must be available before the handler. FastAPI dependencies inside a route run too late.

With `ai`, pass inline parameters through `live_options`, for example `live_options={"timeout": 0.5, "calls": 50, "action": "flag"}`. For chat providers, `max_tokens` is a separate guard argument. When creating a new store, pass `adaptive_options={"threshold": 10, "window": 60, "ttl": 120}` to choose incident settings. Supplied settings must match an existing store.

## Select actions and fallbacks

The base guard always runs first. In monitor or alert mode it never stops the handler. An existing rule match skips inline inference, even in Preview. Inline enforcement requires **both** `Policy(mode="protect")` and `Live(..., shadow=False)`.

| Option | On a suspicious finding |
| --- | --- |
| `action="allow"` | Continue. The finding remains in the local Live history. |
| `action="flag"` (default) | Continue and mark the event for review. |
| `action="throttle"` | Return 429 with Retry-After in seconds, default 30. This is a per-request response, not a persistent hold. |
| `action="block"` | Return 403 before the handler. |

The `fallback` option accepts the same actions and defaults to `"flag"`. It handles unavailable and uncertain answers. Explicitly consider the effect of a provider outage before choosing a restrictive fallback. A normal label always continues to the application's own authorization check. The guard cannot undo a response.

## Use ML first and escalate uncertain cases

A reviewer implements synchronous `analyze(signals, prompt)` and returns `normal`, `suspicious` or `uncertain`. A [ScoredModel](../paxarc/providers.py) accepts a function returning a probability from 0 to 1. With threshold 0.90, scores of at least 0.90 are suspicious, scores up to 0.10 are normal and the middle interval is uncertain. Only an uncertain first label invokes the optional second reviewer.

The following assumes an installed local Ollama model with cloud access disabled, a trusted predictor and an outer layer that supplies a verified scheduling signal. Configure your own latency budget after evaluating the model on your hardware.

```python
from paxarc import Live, Signal, SignalSchema
from paxarc.providers import ScoredModel, create_reviewer

check = Live(
    ScoredModel(predict, threshold=0.90),
    escalate=create_reviewer("ollama", model="qwen2.5:1.5b", timeout=0.8, max_tokens=64),
    schema=SignalSchema((Signal("scheduled", "bool", ("local",)),)),
    values=lambda request: {"scheduled": request["state"]["scheduled"]},
    timeout=1.0, concurrency=2, calls=100, cost_per_call=2, budget=100,
    shadow=True, action="block", fallback="flag",
)
```

For hosted decisions, use `create_reviewer("jev", local_only=False)` or `create_reviewer("gemini", local_only=False)` and explicitly supply `local_only=False` to Live as well. Configure credentials in the process environment per the [provider guide](operations.md). The `ai` shortcut also requires `local_only=False` for hosted services. Use existing [signal permissions](signals.md) to allowlist any fields for a provider.

The inline reviewer receives requests, failures, the sensitive-path boolean and the base window length. No response status exists yet. Local reviewers may also see behavior features, and network reviewers receive them only with `share_behavior=True`. Even loopback Ollama uses the remote field projection. Set `remote_required = True` on custom network clients. All user-supplied hooks and reviewers run as trusted code. Projection is not a sandbox.

### Bound the work

- One total timeout covers both model waits, default 0.2 seconds. The guard keeps at most four model calls active per Live instance by default. If all slots are occupied, the check falls back immediately. A timeout ends the wait. A running model retains its slot until completion and can still incur charges.
- Each Live instance permits 100 attempts by default, counted across requests and both stages. `used` shows attempts. Once exhausted, calls use the fallback until the application replaces the instance. Set both `budget` and `cost_per_call` in the same conservative integer units to add a stricter limit. Provider-side billing, metering and rate limits remain separate. A standalone behavior score needs no reviewer attempts.
- The application must keep identity, volume, learning and signal hooks fast, synchronous and thread-safe. The deadline cannot interrupt arbitrary application code. ASGI uses asyncio worker threads when live or shared checks are enabled. A busy worker pool, queued requests, database waits and the handler itself can extend total HTTP latency. Use finite provider timeouts and call `check.close()` when retiring a model instance.

## Understand the behavioral score

`Live(behavior=Behavior(learning=20, history=128, threshold=40))` scores local observations without an external model. If a reviewer is supplied, it decides how to interpret the features. Attach the same Behavior instance to related operations for cross-endpoint activity. Set `volume` to a function that returns a trusted record count from 0 to one billion. Volume defaults to zero. The guard never inspects request or response bodies to determine size.

The reference is specific to a tenant, actor and operation. Without a scope, the check uses the guard's pseudonymous principal and mapped path or sensitive route bucket. Shared addresses can group unrelated users. Scope names and identities are hashed using a per-instance secret. Aggregate counts include the candidate and use the base guard's time window. The model inputs include `actor_rate`, `tenant_rate`, `operation_rate` (across the tenant), `volume`, `samples`, `learning`, `historical_risk`, `risk` and the following flags.

| Flag | Trigger after warm-up | Points |
| --- | --- | --- |
| `unusual_hour` | UTC hour absent from the retained reference | 20 |
| `unusual_day` | UTC weekday absent from that reference | 15 |
| `unusual_volume` | Volume above three times the median, with median floored at one | 40 |
| `unusual_rate` | Account rate above three times the median for the operation | 30 |
| `unusual_sequence` | The previous accepted operation has never preceded this one in the retained reference | 25 |

Each recent alert for this scope adds five points, up to 20. The score caps at 100. These are heuristic points, not a probability. A standalone score at or above the configured threshold is suspicious. Inspect `check.decisions[-1].evidence` for matched flags and `.risk` for the score. The last 1,000 decisions also record labels, proposed action, shadow state, elapsed milliseconds and failure category without storing raw prompts or input features. Under concurrency the latest decision can belong to a different request.

Only normal, unflagged 2xx responses with no unusual feature update the reference. Python observes the start of the response. A successful status does not prove the transfer completed. Use `learn=lambda request: request["state"]["trusted_training"]` to restrict learning to verified examples, including warm-up. Rejecting unusual samples reduces contamination but cannot guarantee clean training data. New legitimate schedules can require a new trusted learning period.

The history length is a sample cap per key. The default capacity is 1,000 keys per index. Eviction and restarts discard history. This is a bounded process-local heuristic, separate from the [persistent count windows](adaptive.md). It cannot guarantee consistent anomaly scores across machines. Keep the original fixed rules, authorization and shared caps active independently.
