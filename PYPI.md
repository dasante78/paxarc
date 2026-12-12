# Paxarc

[![Paxarc API middleware](https://paxarc.com/paxarc.png)](https://paxarc.com/)

Paxarc counts requests and failed sign-ins inside your Python API. Start in Monitor to see which requests a rule would block while the application continues to answer. Local rules work without an account, network service or model. Optional model reviews run separately.

[Try the browser replay](https://paxarc.com/playground/) · [Documentation](https://paxarc.com/docs/) · [Synthetic benchmarks](https://paxarc.com/labs/) · [Source](https://github.com/dasante78/paxarc)

## Try the FastAPI demo

Use Python 3.11 or newer in a fresh virtual environment.

```sh
python -m pip install 'paxarc[fastapi]==0.2.0a2'
paxarc init --profile rules-only
paxarc demo
```

Visit http://127.0.0.1:8040/private six times in one minute. All six requests return 401. Open http://127.0.0.1:8040/ to see the sixth decision, `would_block` with reason `auth_limit`. Stop with Ctrl+C. Use only synthetic traffic. The demo stores events locally in `.paxarc/`.

## Add monitoring to an app

```python
from fastapi import FastAPI
from paxarc import Policy, protect

app = FastAPI()
guard = protect(app, Policy.from_profile("fastapi-saas", mode="monitor"))
```

See [Python adapters](https://github.com/dasante78/paxarc/blob/main/docs/adapters.md) for Starlette, Django, Flask and generic ASGI or WSGI applications. This alpha keeps counters per process. Keep your own authorization in place and review the [security limits](https://github.com/dasante78/paxarc/security/policy) before testing. Apache-2.0.
