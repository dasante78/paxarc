# PaxBench 0.2

[Automation and AI review](automation.md) compares request rules, a small classifier and a local language model across 12 paired examples. It separately reports which requests were stopped and which events were flagged.

For decisions in Enforce mode see the separate [paired policy experiment](policies.md). Run `python -m paxarc.cli compare` to see which requests change. The flag study below retains its original fixtures.

Run from the engine checkout after installing the test extras. The module form always uses your current source tree.

```sh
python -m paxarc.cli bench --check --timing > results.json
python benchmarks/summary.py results.json
python -m pytest -q
```

Pushes, pull requests and manual runs trigger the same checks on GitHub. Each run retains a summary with the commit, counts and timings. For comparisons use the same Python version and machine. For stable JSON omit --timing. No external requests or model credentials are needed.

## What counts as a regression?

- The 1,300 Python-generated snapshots use seed 27. Their SHA-256 fingerprint and all 12 original result rows are anchored to the 0.1 experiment. We compare detected positives and false flags separately for each configuration and family, and overall for each profile. A drop in detections or a rise in false flags fails --check. The result JSON still prints on failure.
- Profile rows evaluate deterministic thresholds only. All eight use 60-second windows. Recorded count and failure values are synthetic observations, not a full request history. Never rank models using these numbers. The statistical comparison adds a separate offline alert at 85 requests to the default rules. It cannot cause a block.
- Runtime scenarios invoke the ASGI middleware against an in-memory application. Each sequence starts with new counters and a controlled clock. Every step checks app invocation, response status, Retry-After, event count, reason and action. Each trace shows the final step. An incomplete set or a failed step fails --check. The ownership example's application independently returns 403 in monitor and alert. In protect the guard returns it before the application runs.
- Timing interleaves 5,000 allowed requests per path after 250 warm-ups. It measures a minimal ASGI stub with and without a guard. The percentile uses nearest rank. No HTTP server, database, network, external log sink, model, FastAPI routing or concurrency is included. This is a microbenchmark, never a release threshold.
- Tooling defaults are a starting point. Add a labeled case for each new policy and an explicit regression test for every fix. Do not silently regenerate paxarc/baseline.json. Review the tradeoff in a pull request, keep the old result in Git history and replace the reference only after accepting the change. Snapshot fields are defined by paxarc.bench.snapshot. Version the corpus separately from changes to the engine.

Next experiments should use independent held-out applications, production-like concurrency and consented, de-identified evaluation data before drawing conclusions about real users. Compare language models only with identical inputs and report availability, latency, false flags and inference cost.
