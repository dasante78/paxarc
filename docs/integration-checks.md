# SDK release checks

Start at the repository root with a fresh Python 3.11+ virtual environment
and Node.js 20.3+. Dependency installation may need registry access.

```sh
python -m pip install '.[fastapi,test,decision]'
npm --prefix sdk/js ci --ignore-scripts --no-audit --no-fund
```

## Offline checks

Run each command and require a zero exit status. No provider keys are needed.

```sh
python -m pytest -q -rs tests
paxarc bench --check
python -m paxarc.routing_bench
python -m compat.export --check
(
  cd sdk/js || exit 1
  npm run typecheck &&
  node --test test/engine.test.js test/compat.test.js test/fastify.test.js &&
  npm pack --dry-run --ignore-scripts --offline
)
```

- Check for skipped tests, particularly the TypeSafe SDK test. It uses an
  in-memory transport. The Python suite also exercises FastAPI, Starlette,
  Django, Flask, signal filtering, queue limits and reviewer failures.
- Expect an empty `regressions` array and a passing routing `failure_check`.
  The [shared fixtures](../compat/README.md) cover 27 sequential cases
  and 1,851 requests per adapter. Express uses simulated responses here.
  Fastify uses request injection. Investigate stale fixtures before updating them.
- Check the package listing for `index.js`, `fastify.js`, `engine.js`,
  `index.d.ts`, `fastify.d.ts` and `common.d.ts`. The dry run publishes nothing.

## Express loopback check

Run `npm --prefix sdk/js test` for the full JavaScript suite. The Express
integration tests bind an ephemeral port on `127.0.0.1` to check streaming,
headers and hook errors. Record any omitted checks with the revision and
runtime versions. These synthetic tests establish behavior on the covered
cases. They do not measure production accuracy or live model quality.

## Alpha 2 advisory checks

Run these from the engine checkout with Python 3.11+ and Node 20.3+.

```sh
python -m compat.replay --all | node sdk/js/replay.js --check
python -m paxarc.worker --demo
python -m pytest -q tests/test_provider_bench.py
```

Expect 16 recipes and 48 matched results. The temporary worker should record four reviews, eight findings and two disagreements. The provider test replays the saved labels without a model. To repeat the real local experiment see [provider measurements](../benchmarks/providers.md). CI uses no model credentials. After packing, check that the SDK includes contracts, pipeline, recipe and models alongside the two web adapters, each with its TypeScript declaration.
