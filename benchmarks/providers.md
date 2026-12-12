# Measure a model against local checks

The [recorded run](qwen-local.json) used Qwen 2.5 1.5B at Q4_K_M through Ollama 0.40.16 on Metal on 2026-12-12. It evaluated the same 12 [synthetic snapshots](routing.md) three times in the same order. Every pass returned identical labels. The repetitions measure consistency and timing. There are only 12 distinct examples.

| Configuration | Detected per 6 positives | False flags per 6 routine | Misses |
|---|---:|---:|---:|
| Rules | 3 | 1 | 3 |
| Rules with statistics | 5 | 3 | 1 |
| Model alone | 1 | 0 | 5 |
| Rules with model | 3 | 1 | 3 |

The model marked only the five-failure case suspicious. It missed the ownership denial and four other positive examples. Its only detection was already caught by the guard. The measured duration of the first review was 633.08 ms, median 102.52 ms and nearest-rank p95 133.91 ms. All 36 returned an accepted label. This timing includes the pipeline, loopback and model. It does not measure middleware overhead. No hosted API charges were incurred. Hardware and electricity costs were not measured.

## Reproduce

Use a machine with the model already installed. In one terminal start an isolated [local-only Ollama](https://docs.ollama.com/faq) instance.

```sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:18539 ollama serve
```

Check the local startup message confirms cloud is disabled. From the Python repository root in a second terminal run

```sh
python -m paxarc.provider_bench --provider ollama --port 18539 --model qwen2.5:1.5b --repeats 3 --call-limit 36
```

Stop the temporary server with Ctrl+C. The comparison uses a fixed [structured response](https://docs.ollama.com/capabilities/structured-outputs), seed 27, temperature zero, and the prompt in [provider_bench.py](../paxarc/provider_bench.py). Each model input has five core fields. Ownership information reaches the model only indirectly through the HTTP status. No ground truth, earlier findings or actor identifiers are given to it. Some cases have identical inputs and opposite labels.

A positive is detected only by a suspicious label. Unavailable and uncertain outputs count as misses for positive cases and are also tallied separately. Combined columns preserve either suspicious label. They reuse the model's recorded output. The command fails on unavailable responses. CI replays archived labels to check scoring and prompt identity without loading the model.

For hosted Jev or Gemini Decisions, review [the adapter guide](../docs/decision.md) and get approval for the synthetic inputs and charges first. The command requires both an explicit provider and `--allow-hosted`, plus a call limit covering the full run. At most five passes or 60 attempts are permitted. A call cap cannot enforce a dollar budget. Reconcile costs with the provider's records. Never check credentials or raw provider responses into source control.
