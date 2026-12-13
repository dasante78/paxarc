[![Paxarc — Defend your endpoints with AI. Python and Node.js middleware.](docs/paxarc.png)](https://paxarc.com/)

[**Run a sample app**](https://github.com/dasante78/paxarc-examples) · [Setup guides](https://paxarc.com/docs/) · [Quickstart](#first-five-minutes) · [Starter settings](https://paxarc.com/hub/) · [Architecture](ARCHITECTURE.md) · [Benchmark results](https://paxarc.com/labs/)

# Paxarc

Paxarc is open-source software that protects web endpoints in Python and Node.js applications. Request rules can stop excess traffic and enforce access decisions supplied by your app. An optional [live check](docs/live.md) can score a request before it reaches the handler. Try it in shadow mode, then choose whether a suspicious result should flag, throttle or block. A separate [background worker](docs/supervisor.md) reviews completed activity. Review the proposed restriction, preview which past requests it would have stopped, then pause one account’s exports without interrupting other accounts. You choose the checks, what data they see and when they run. Start in **Preview** (`monitor`) to see what a policy would block while your application keeps answering requests.

**Try one decision in your browser.** [Compare request six](https://paxarc.com/playground/#second=rules-only&other=protect) after five failed sign-ins. The reader now has a valid session. In Preview, the app returns **200**. In Enforce mode, the same history triggers a **429** before the app runs. Change the failure limit and replay the same traffic to see who would be affected.

| What you want to do | Where to start |
| --- | --- |
| Limit exports, tool permissions and model spending | [Python action checks](docs/actions.md) or [Node.js action checks](sdk/js/ACTIONS.md) share a rolling allowance across routes. |
| See why a request was flagged | Inspect the action, reason and counters in the [event replay](https://paxarc.com/engine/). |
| Choose a policy | Compare [eight starter settings](https://paxarc.com/hub/) or tune a fixed window in the Playground. |
| Review selected events | [Configure review steps](https://paxarc.com/specs/recipes/) and replay them in Python or Node.js. Background findings are advisory. |
| Measure a change | Run [PaxBench](benchmarks/README.md) against 1,300 synthetic cases and check both detections and false flags. |

Local enforcement needs no account, API key or model. This is an **Apache-2.0 public alpha** distributed from source. Keep application authorization in place. Base counters reset per process. Opt in to persistent operation limits and expiring holds for shared state. Read the [operating limits](SECURITY.md) before evaluating it on a service.

## Start in shadow mode

In an existing FastAPI, Starlette or Flask app, use the local behavioral check without credentials.

```python
from paxarc import protect

guard = protect(app, mode="monitor", ai="behavior")
```

For Express, use the [Node SDK](sdk/js/LIVE.md) from a checkout.

```js
import { protect } from "@paxarc/basic";
app.use(protect({mode: "monitor", ai: "behavior"}));
```

Start with trusted traffic and an authenticated identity. A shared address can group unrelated users. The behavioral check needs a learning period. [Compare shadow with enforcement](https://github.com/dasante78/paxarc-examples/tree/main/apps/documents) on a fictional export, [share quotas in Django](https://github.com/dasante78/paxarc-examples/tree/main/apps/tenants), or [review an Express sign-in](https://github.com/dasante78/paxarc-examples/tree/main/apps/sessions). Open the [local console](docs/supervisor.md) with `paxarc dashboard` after setting up Python storage.

## Connect your application

Choose a working example with setup instructions and tests. The examples repository pins both SDKs to one Git revision.

| Runtime | Examples |
| --- | --- |
| Python | [FastAPI](https://github.com/dasante78/paxarc-examples/tree/main/python/fastapi) · [Django](https://github.com/dasante78/paxarc-examples/tree/main/python/django) · [Flask](https://github.com/dasante78/paxarc-examples/tree/main/python/flask) · [Starlette, ASGI and WSGI](https://github.com/dasante78/paxarc-examples/tree/main/python) |
| Node.js | [Express](https://github.com/dasante78/paxarc-examples/tree/main/node/express) · [Fastify](https://github.com/dasante78/paxarc-examples/tree/main/node/fastify) · [Next.js, NestJS and Hono via Express](https://github.com/dasante78/paxarc-examples/tree/main/node) |

### See one account paused and restored

```sh
git clone https://github.com/dasante78/paxarc-examples.git
cd paxarc-examples
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m adaptive.walkthrough
```

The first fictional export succeeds. After a local scoring function flags the event, the script simulates operator approval. Alice’s next export receives **429** while Bob’s receives **200**. Rollback restores access. [Try the CLI yourself](https://github.com/dasante78/paxarc-examples/tree/main/adaptive) or run `npm run adaptive` from [sdk/js](sdk/js/ADAPTIVE.md) after installing its dependencies on Node 24.

- [Set up your guard and review activity](docs/operations.md) with `paxarc setup`, `doctor`, `watch` and `investigate`. Export aggregate reports for review or opt in to an HTTPS webhook.
- [Apply limits and review holds](docs/adaptive.md) across workers on one host. Only explicit volume rules can activate automatic holds. Model suggestions require approval.
- [Connect Python and Node hosts](docs/coordinator.md) through an experimental private coordinator. Test outage behavior before relying on it.

## Try rules, machine learning and a language model

[Explore 12 fictional automation cases](https://paxarc.com/automation/) or run `python -m paxarc.automation_bench` in the checkout for the rules and a small example classifier. The [benchmark guide](benchmarks/automation.md) shows how to add a local language model and reproduce the comparison. The model reviews saved event details. It cannot block a request or grant access.

## First five minutes

Clone the repository and choose either runtime. These commands use a POSIX shell.

```sh
git clone https://github.com/dasante78/paxarc.git
cd paxarc
```

### Python 3.11+ with FastAPI

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install '.[fastapi]'
paxarc init --profile rules-only
paxarc demo
```

### Node.js 20.3+ with Express 5

```sh
cd sdk/js
npm ci --ignore-scripts
npm run demo
```

### Read the first decision

With one demo running, use a second terminal to send six requests within a minute.

```sh
for i in 1 2 3 4 5 6; do
  curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8040/private
done
```

The demo route always returns **401** when reached. Look at the [Python event viewer](http://127.0.0.1:8040/) or the Node terminal. Request six records `would_block` with reason `auth_limit`. All six responses still come from the app.

Stop with Ctrl+C. To try enforcement locally, restart with `paxarc demo --protect` or `npm run demo -- --protect` and repeat. The sixth response becomes **429**. Restart without the flag to return to Preview. Use synthetic traffic only. The Python demo writes events to `.paxarc/` and shows recent activity on loopback.

## Compare a proposed rule

After stopping the Python demo, run a paired experiment with synthetic traffic.

```sh
paxarc compare
paxarc compare --base rules-only --candidate 120/4/60 --json
```

The first command compares Default limits (`rules-only`) with Stricter limits (`fastapi-saas`) in Enforce mode. Across 220 final requests, the stricter limits correctly stopped 7 more and blocked 10 more by mistake. The second command isolates a single change, lowering the failure limit to four. [Explore 30 configurations](https://paxarc.com/labs/) or [inspect the workload and limitations](benchmarks/policies.md).

## Choose an integration

| Application | Guard | Guide |
| --- | --- | --- |
| FastAPI or Starlette | `protect(app)` | [Python adapters](docs/adapters.md) |
| Flask | `install_flask(app)` | [Python adapters](docs/adapters.md) |
| Django or generic callable | `wrap_asgi(application)` or `wrap_wsgi(application)` | [Python adapters](docs/adapters.md) |
| Express 5 | `app.use(createGuard().middleware)` | [Node and TypeScript](sdk/js/README.md) |
| Fastify 5 | `installFastify(app)` | [Fastify hooks](sdk/js/FASTIFY.md) |

Both runtimes implement local rules and advisory review. Python supports [typed signals](docs/signals.md), a [bounded inbox](docs/inbox.md), [composable reviews](docs/pipeline.md), [Jev](docs/decision.md) and [structured findings](docs/findings.md). Install the JavaScript SDK from the checkout. Both SDKs are available from GitHub.

### Try review without any service

From the engine checkout with Python 3.11+ or Node.js 20.3+, replay the [same recipe](docs/recipes.md) and inspect how each reviewer voted. The worker demo also shows the [SQLite queue](docs/durable.md) and [offline report](docs/worker.md).

```sh
python -m compat.replay
node sdk/js/replay.js
python -m paxarc.worker --demo
```

For Node see [signals and findings](sdk/js/CONTRACTS.md), [pipeline](sdk/js/PIPELINE.md) and [model clients](sdk/js/MODELS.md). Both languages support Jev, Gemini Decisions, Ollama and compatible chat endpoints. The hosted decision adapters are tested with simulated responses. See the [real local Qwen measurement](benchmarks/providers.md) and [shared advisory checks](compat/ADVISORY.md).

## Add a guard to FastAPI

```python
from fastapi import FastAPI
from paxarc import Policy, protect

app = FastAPI()
guard = protect(app, Policy.from_profile("rules-only", sensitive=("/billing",)))
```

Run the standalone example with `uvicorn examples.app:app --no-proxy-headers`. The SDK accepts an explicit Policy and never reads the demo config. Set mode to "alert" to log suspicious activity or "protect" to enforce. Start in Preview mode (`monitor`). Inspect guard.events (last 1,000 events), or supply a fast, nonblocking sink(event) that queues records for your own storage. The built-in log is volatile. Sink errors are logged and do not interrupt requests. Request bodies, headers and query strings stay outside the event schema.

Each configured sensitive path has its own fixed window. Other paths share one per principal. After the configured request allowance or count of observed 401/403 responses, additional requests in that window return 429 and Retry-After in protect mode. guard.reset() clears windows with a reset event. To disable enforcement, switch back to monitor and restart.

Optional trusted hooks on protect include principal(scope) for a verified stable user or session ID, and denied(scope) for an application-owned boolean authorization decision (True yields 403 in protect mode). Supply both from trusted middleware that runs first. Normal FastAPI dependencies run too late for these hooks. Keep your own authorization in place. Never use a client-supplied identity. Without a principal the guard uses the ASGI peer address. Configure trusted proxies upstream carefully. Shared addresses can cause false positives. The guard keeps 10,000 buckets per process by default. Eviction, restarts and multiple workers change effective limits. This alpha is unsuitable as the sole control.

## Starter settings and optional review

[Compare starter settings](PROFILE.md#choosing-limits-and-optional-review) by name, limits and optional review. `paxarc profiles` lists stable IDs for commands. `paxarc profiles hybrid` shows the full record. Use `paxarc init --profile hybrid` in a new demo folder. To use downloaded JSON, review it and call paxarc.profiles.parse on the text, then explicitly copy approved limit, failures and window values into Policy. Profiles cannot select a network destination, install code or grant blocking permission. See [profile format](PROFILE.md).

`paxarc analyze openapi.json` extracts a local route inventory from a JSON OpenAPI document. Review .paxarc/routes.json before configuring sensitive paths. The security indicator is a declaration hint only. No policy is activated automatically.

`paxarc review hybrid --limit 5` sends at most five flagged demo events to the configured fast endpoint, escalating uncertain results to a configured reasoning model. Each receives the chosen profile prompt, status, counts, window size and sensitive flag. Set PAX_FAST_URL to an exact operator-approved endpoint such as http://127.0.0.1:11434/api/chat and PAX_FAST_MODEL to an installed model name. For OpenAI-compatible JSON chat use an HTTPS chat completions URL and optional PAX_FAST_TOKEN. PAX_DEEP_URL, PAX_DEEP_MODEL and PAX_DEEP_TOKEN configure the second stage. Hosted inference may incur charges. Never commit tokens. An absent or incompatible provider reports unavailable. Models implement analyze(signals, prompt) and return normal, suspicious or uncertain. Review is offline from the request path and has no action permissions.

## Benchmarks (PaxBench)

From the repository root, install the test dependencies with `python -m pip install ".[fastapi,test,decision]"`. Run `paxarc bench --check --timing > results.json` and `python -m pytest`. Version 0.2 adds middleware sequences, profile comparisons and optional in-memory timings. The original experiment replays 1,300 seeded synthetic snapshots across document ownership, checkout failures and API consumption. Each row counts flagged positives and false flags. Volume checks more than 120 requests, rules add 5 failures or explicit ownership denial, statistics add a one-sided three-sigma check with assumed mean 40 and deviation 15. The generator includes benign bursts and low-signal positives. These correlated toy labels do not measure production prevention or model quality. No WAF or LLM is evaluated. See paxarc/bench.py for the full generator.

[Cross-runtime replay](compat/README.md) · [Routing experiment](benchmarks/routing.md) · [Build log](BUILD_LOG.md) · [Release checks](docs/integration-checks.md)

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](LICENSE)
