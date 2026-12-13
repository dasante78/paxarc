# Operate Paxarc

Start with the [FastAPI walkthrough](https://github.com/dasante78/paxarc-examples/tree/main/adaptive) to see a 200, a proposed change, a 429 for one account, a successful control request and a rollback. Use synthetic data. You can follow the steps below without any hosted services.

**For live checks**, see [the inline guide](live.md). **For persistent analysis, temporary caps and the operator dashboard**, see [the supervisor guide](supervisor.md).

## Install and choose where state lives

Use Python 3.11+ and a private POSIX directory on local disk. From a checkout of this repository, with your virtual environment active, run

```sh
python -m pip install '.[fastapi,decision]'
export PAXARC_HOME="$PWD/.paxarc"
paxarc setup --mode monitor --defense approval --threshold 10 --window 60 --ttl 120 --retention 86400
paxarc doctor
paxarc status
```

Alternatively run `paxarc setup --interactive` in a fresh directory. Setup creates `settings.json` and `defense.sqlite` under `PAXARC_HOME` (default `.paxarc`). Each CLI command here accepts `--home`. Use the same absolute directory for the CLI and application, under the same owner. Exclude it from source control, images and web roots. Keep permissions at 0700 for the directory and 0600 for the database. The original `paxarc init` and `demo` use separate demo files. Existing guards opt in explicitly. Setup refuses to overwrite settings or state.

## Connect your app

Assume an existing FastAPI `app` with an outer authentication component that populates ASGI state **before** this guard. Verify resource permissions independently on every request.

```python
from paxarc import protect
from paxarc.settings import guard_options

def trusted_scope(request):
    if request["path"] != "/export" or request["method"] != "GET":
        return None
    identity = request["state"]
    return {
        "tenant": identity["organization_id"],
        "actor": identity["account_id"],
        "operation": "export",
    }

guard = protect(app, **guard_options(trusted_scope, sensitive=("/export",)))
```

Use stable, nonempty verified IDs and a fixed non-sensitive operation name. A scope of `None` skips this extra tracking. Supply a separate `principal` hook for ordinary per-user limits. Otherwise a shared address can group unrelated users. [Adapters](adapters.md) and [trusted scope](adaptive.md) explain ordering and alternate integrations.

The guard loads `mode` and `profile` at startup. Configure separate development and deployment workspaces through `PAXARC_HOME`. An optional `paxarc setup --inline shadow --latency-ms 200 --action throttle --fallback flag` enables the configured reviewer on explicit sensitive paths through `guard_options`. The same settings work with the [Node helper](../sdk/js/LIVE.md). Default inline mode is off. Set `--inline enforce` **and** guard mode `protect` to apply a live restrictive action. Shared settings do not share per-process review budgets. Use `doctor --connect` to request one synthetic check. Change `PAXARC_MODE` to `protect` and restart only after checking Preview decisions. `monitor` records would-be stops, `alert` also warns, and `protect` enforces them. The independent database mode `observe` records incidents, `approval` requires an operator, and `auto` can activate a temporary hold from a configured successful volume threshold in Enforce mode. Model recommendations and baseline changes never automatically activate a hold. Reviewers cannot edit rules, authorize users or revoke data already returned.

## Investigate an incident

```sh
paxarc logs --limit 20
paxarc incidents
paxarc preview 1
paxarc history
paxarc rules
```

`logs --follow` polls once per second. These local records contain sensitive metadata, including pseudonymous scope references. Check the operation, trigger, count, expected activity, successful responses and remaining risk. Preview counts retained matching outcomes. It cannot establish whether they were legitimate. Check application records independently. A busy account may be running an authorized batch.

For example, if incident 1 is pending and `current_version` is 0, run `paxarc approve 1 --version 0` or `paxarc reject 1 --version 0`. Confirm the effect with a matching request and an unrelated control. Run `paxarc preview 1` again. If active at version 1, run `paxarc rollback 1 --version 1` to end the hold early. If the version is stale, reread and review before deciding. Active holds expire automatically.

To change the ongoing per-account cap for an operation across all tenants, read `defense.version` with `paxarc status`. For example, `paxarc set-limit export 5 --version 2` changes the allowed requests per window. Check `paxarc rules` and the version again. `paxarc set-limit export off --version 3` removes this cap. Caps count attempts, whereas the volume trigger counts successful responses. The [Python API](adaptive.md) also supports tenant totals and actor-specific limits.

## Choose how to review

```sh
paxarc investigate --limit 20
paxarc investigate --limit 10 --review --propose --format json
paxarc watch --polls 30 --interval 2 --limit 10 --propose
```

The first command summarizes recent events and incidents separately without a model call. The second reviews the latest retained events, including successes, with one configured reviewer and requests proposals for suspicious findings. Without `--propose` reviews stay in the report. The watcher starts with the latest batch and reviews newer rows during subsequent polls. It reports gaps if it falls behind. Its cursor lives in memory, so a restart can repeat calls. For durable jobs, see the [separate queue](durable.md). Check unavailable, skipped and uncertain reviews before drawing conclusions.

For a fresh workspace choose one of these options on `paxarc setup`. Run the app with that workspace to collect events. `doctor` checks configuration locally. Check actual connectivity separately with `paxarc investigate --limit 1 --review` after recording a synthetic event.

| Reviewer | Setup options | Environment in the reviewer process |
| --- | --- | --- |
| Local threshold | `--provider statistics` (default) | None |
| Local Ollama | `--provider ollama --model qwen2.5:1.5b` | Installed model, cloud disabled. Optional `PAXARC_OLLAMA_URL` at numeric loopback /api/chat |
| TypeSafe Jev | `--allow-hosted --provider jev` | `TYPESAFE_API_KEY` and the decision extra |
| Gemini Decisions | `--allow-hosted --provider gemini` | `GEMINI_API_KEY` |
| OpenAI | `--allow-hosted --provider openai --model MODEL_ID` | `OPENAI_API_KEY` |
| Anthropic | `--allow-hosted --provider anthropic --model MODEL_ID` | `ANTHROPIC_API_KEY` |
| Chat Completions endpoint | `--allow-hosted --provider compatible --model MODEL_ID` | Trusted HTTPS `PAXARC_COMPATIBLE_URL` and optional `PAXARC_COMPATIBLE_KEY` |

Substitute an available model ID for chat providers. Use a secret manager and keep credentials out of config, logs and shell history. `PAXARC_PROVIDER` and `PAXARC_MODEL` override reviewer selection on load. They cannot enable hosted access on a local-only configuration. Check any local service's own data handling. Network reviewers use the remote field projection even on loopback. The CLI reconstructs counts, status and window with a wildcard route, so it lacks path or account context and the sensitive-path flag is false. For approved context or multiple stages, use [typed signals](signals.md), [pipelines](pipeline.md) and [custom classifiers](https://github.com/dasante78/paxarc-examples/tree/main/python/reviewers).

`--calls 10 --timeout 8 --max-tokens 256` sets a per-pipeline attempt limit, timeout in seconds and chat output limit. Optionally use `--cost-per-call 2 --budget 10` to permit up to five attempts in your own estimated units. Restarting resets budgets. Providers can keep processing after a timeout. Use independent provider-side spending controls.

## Share a minimal summary

```sh
paxarc investigate --review --format markdown > "$PAXARC_HOME/review.md"
paxarc investigate --format html > "$PAXARC_HOME/report.html"
paxarc investigate --format json
```

The local HTML dashboard is a static snapshot. Reports allowlist aggregate counts and fixed follow-up advice. Inspect even aggregate data before sharing. If permitted, give only the reviewed Markdown to Codex or Claude in a session without access to private logs. Ask it to separate observed facts from hypotheses, identify possible missed cases and legitimate explanations, then propose a test and rollback plan for each rule change. Confirm the evidence locally before acting.

To post the same JSON summary when events are present, configure `PAXARC_WEBHOOK_URL` in the reviewer environment and pass `--webhook` to investigate or watch. Use an approved HTTPS receiver. Redirects are disabled. A failed delivery raises an error. There is no delivery queue.

## Deploy and troubleshoot

- Confirm the scope runs before the handler, the path matches exactly, the account is verified and all workers use the same state. A 200 following a proposal is expected until a hold is active and enforcement enabled.
- Check permissions, disk capacity, lock contention, clock and logs. The synchronous local store adds request work. The default local guard can continue with base rules on a store failure. Alert on lost events. Do not put SQLite on a network filesystem.
- Keep ordinary per-process counters separate from the persisted scope counters. For multiple Python or Node hosts, evaluate the [experimental coordinator](coordinator.md) on a private network. For Node, use the [Node API](../sdk/js/README.md) with a separate database. Settings files are portable. Databases are runtime-specific.
- Pin a tested source revision. Inspect [container and framework examples](https://github.com/dasante78/paxarc-examples). Stage changes in Preview. Before upgrading, stop writers and back up the private store with SQLite tooling. Restore code and its matching store together if needed. Review [security boundaries](../SECURITY.md) before deployment.
