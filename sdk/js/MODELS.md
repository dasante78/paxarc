# Choose a Node review model

For pre-response decisions, see [live review](LIVE.md). A [pipeline](PIPELINE.md) reviews a recorded response. The guard makes
enforcement decisions locally. For model-assisted operator review, see
[scoped protection](ADAPTIVE.md).

## Use the same configuration as Python

Use `settings.json` from `paxarc setup`, or create this minimal file in
a private `.paxarc` directory under the working directory.

```json
{
  "mode": "monitor",
  "profile": "rules-only",
  "provider": "statistics",
  "local_only": true,
  "max_tokens": 256,
  "calls": 10,
  "timeout": 8,
  "budget": 0,
  "cost_per_call": 0
}
```

```js
import { createGuard } from "@paxarc/basic";
import { loadSettings, guardOptions, createPipeline } from "@paxarc/basic/settings";

const settings = loadSettings();
const options = guardOptions(settings);
const guard = createGuard(options);
const pipeline = createPipeline(settings);
const event = { requests: 90, failures: 0, status: 200, route: "*", reason: "normal" };
const findings = await pipeline.run(event, { window: options.window });
console.log(findings.map(f => f.label)); // ["normal", "suspicious"]
```

`loadSettings(directory)` reads a regular `settings.json` of up to 8 KiB.
The directory defaults to `PAXARC_HOME` or `.paxarc`. `PAXARC_MODE`,
`PAXARC_PROVIDER` and `PAXARC_MODEL` override file values. Keep credentials
in provider-specific environment variables. By default `guardOptions` returns
the mode and profile limits. When `inline` is `shadow` or `enforce`, pass
`guardOptions(settings, {sensitive:["/report"]})` to activate the configured
reviewer for those paths. Add `defense` and `scope` separately for shared
state. `createPipeline` creates one stage, with one concurrent model call
and a lifetime call cap for that instance. Reuse it across events.

## Select a provider

`createReviewer` defaults to local statistics. Set `localOnly: false`
(`local_only: false` in the file) to authorize a hosted provider. For chat
models supply `model` or `PAXARC_MODEL`, and choose a compatible model for
the required output format. Hosted calls can incur charges.

| Provider | Configuration |
| --- | --- |
| `statistics` | In-process fixed count check. No credentials. |
| `ollama` | Installed local model. `PAXARC_OLLAMA_URL` defaults to `http://127.0.0.1:11434/api/chat`. Only numeric loopback and `/api/chat` are accepted. Run a trusted Ollama server with cloud features disabled. The client rejects cloud model suffixes but cannot enforce server behavior. |
| `openai` | `OPENAI_API_KEY`. Uses the [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create/) with `store: false` and a strict three-label JSON schema. |
| `anthropic` | `ANTHROPIC_API_KEY`. Uses [Claude Messages with structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs). |
| `compatible` | `PAXARC_COMPATIBLE_URL` with a trusted HTTPS chat completions URL without query parameters, plus optional `PAXARC_COMPATIBLE_KEY`. |
| `gemini` | `GEMINI_API_KEY` for the Gemini decision model. |
| `jev` | `TYPESAFE_API_KEY` for the Jev decision model. |

```js
import { Pipeline } from "@paxarc/basic/pipeline";
import { createReviewer, Budgeted } from "@paxarc/basic/models";

const model = createReviewer({ provider: "ollama", model: "qwen2.5:1.5b", maxTokens: 256 });
const reviewer = new Budgeted(model, { calls: 10, costPerCall: 2, budget: 10 });
const pipeline = new Pipeline([{
  layer: "2", source: "local_chat", destination: "remote", when: "flagged", model: reviewer,
}], { maxCalls: 1, timeout: 5 });
```

Every network stage, including loopback, requires `destination: "remote"`.
The pipeline sends five core fields and explicitly approved remote fields.
Keep private data out of prompts and custom signals. Direct calls to
`analyze` bypass projection. The lower-level `ChatModel`,
`GeminiDecisionModel` and `DecisionModel` constructors remain available
for applications managing their own endpoints and credentials.

## Set limits and handle failures

- In this example, reservations allow at most five calls, even if some
  fail or time out. `reviewer.used` reports dispatched attempts. Supply
  both budget and per-call reservation in consistent whole units, or
  omit both to enforce just the call count. The estimate is per instance
  and resets on restart. Provider billing and cross-worker caps require
  separate controls.
- Factory chat outputs default to 256 tokens and accept 1–4,096. Each
  built-in network client refuses redirects, limits responses to 64 KiB
  and applies an eight-second timeout. A pipeline can cancel earlier.
  Cancellation does not guarantee the provider stopped work.
- Network errors, malformed model output and exhausted reservations
  produce an `unavailable` finding through the pipeline. The original
  response and guard finding remain intact. Automated provider tests
  simulate transport without requiring live credentials.

## Supply your own score

Pass `new ScoredModel(predict, { threshold: 0.85 })` from the models entry
point as a pipeline stage model. Trusted `predict(signals, signal)` returns
a probability of suspicious activity in [0, 1], synchronously or via a
promise. Scores at least 0.85 are suspicious, scores with at least 0.85
confidence in normal use are normal, and the rest are uncertain. Set a
threshold above 0.5 and at most 1 based on your evaluation. Register any
network predictor with a remote destination. See the [offline example](adaptive-example.js).
