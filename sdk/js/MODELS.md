# Optional Node review clients

Use a trusted endpoint. A pipeline stage must declare the remote destination for every network client, including loopback. The pipeline sends the five core fields and explicitly approved remote fields. Keep credentials and user content out of prompts and signals. Direct calls to analyze bypass projection.

```js
import { Pipeline } from "@paxarc/basic/pipeline";
import { ChatModel } from "@paxarc/basic/models";

const stack = new Pipeline([{
  layer: "2", source: "local_chat", destination: "remote", when: "flagged",
  model: new ChatModel("http://127.0.0.1:11434/api/chat", "qwen2.5:1.5b", { ollama: true }),
}], { maxCalls: 1, timeout: 5 });
```

Constructing the stack makes no call. Running it on a flagged event contacts the configured model. Use a locally installed model with Ollama cloud features disabled for an offline trial. For a compatible HTTPS chat completions endpoint, omit ollama and optionally provide a token in the constructor options from a secret store. The same interface supports an operator-chosen reasoning model at layer 3.

For classification with a decision model, import `GeminiDecisionModel` from the models entry point. Supply an apiKey option or GEMINI_API_KEY via the environment. It asks Google's Decisions API for the same three labels as the Python adapter. Hosted calls can incur charges. For Jev use `DecisionModel` with an apiKey option or TYPESAFE_API_KEY. Its request matches the uncompressed TypeSafe 0.7.6 SDK payload.

Each client refuses redirects and limits the response to 64 KiB. The pipeline can cancel the request. An additional eight-second client timeout applies. Cancellation does not guarantee the provider stopped work. Tests use simulated transport. A single real synthetic request was also verified on loopback with Qwen 2.5 1.5B. No hosted model was queried.
