# Connect a Python web app

Install once at application startup. Start with the default monitor policy. All examples below use in-memory counters and run without a model.

| Existing app | Integration | Access events |
| --- | --- | --- |
| FastAPI or Starlette | `guard = protect(app, policy)` | `guard.events` |
| Flask | `guard = install_flask(app, policy)` | `guard.events` |
| Django ASGI or another ASGI callable | `application = wrap_asgi(application, policy)` | `application.guard.events` |
| Django WSGI or another WSGI callable | `application = wrap_wsgi(application, policy)` | `application.guard.events` |

```python
from paxarc import Policy, protect
from paxarc.adapters import install_flask, wrap_asgi, wrap_wsgi

policy = Policy(sensitive=("/private",))
```

Choose one integration per application. In Django keep the project's existing settings and wrap the callable in the entry point your server loads. For example, in `asgi.py` use `application = wrap_asgi(get_asgi_application(), policy)`. For `wsgi.py` use `application = wrap_wsgi(get_wsgi_application(), policy)`. The [standalone Django example](../examples/django_app.py) configures its own demo settings.

## Try locally

From the repository checkout in a virtual environment, install dependencies and run one server at a time.

```sh
python -m pip install '.[fastapi,starlette,django,flask,test]'
python -m pytest tests/test_adapters.py tests/test_engine.py
python -m flask --app examples.flask_app run
# Or
uvicorn examples.starlette_app:app --no-proxy-headers
# Or
uvicorn examples.django_app:app --no-proxy-headers --lifespan off
```

Visit `/` for the current mode and `/private` for a synthetic 401. In monitor mode, the sixth consecutive 401 in a minute from the same peer produces a `would_block` event under the example policy. Setting `mode="protect"` in the policy and restarting makes that sixth request return 429 with a Retry-After header. A trusted denial returns 403 in protect mode. Switch back to monitor and restart to stop enforcement.

## Optional trusted hooks

A trusted outer middleware can set request-local values in ASGI `scope["state"]` or WSGI `environ["paxarc.state"]` before calling the wrapper. Supply only verified values. For example, if your outer middleware always provides an opaque account identifier and an authorization decision, pass these options to the wrapper.

```python
application = wrap_wsgi(
    application,
    policy,
    principal=lambda scope: scope["state"]["account_id"],
    denied=lambda scope: scope["state"]["access_denied"],
)
```

Use `None` for an anonymous principal and a strict boolean for the denial. Hook exceptions propagate. Keep application authorization in place. Flask request handlers, Django middleware inside the wrapped application and FastAPI dependencies run too late to supply these values. Avoid identity claims from incoming headers. Without a principal, the peer address determines the bucket. Shared peers, including proxies, can group multiple users together.

WSGI hooks see only `type`, `method`, decoded application-relative `path` from PATH_INFO, `client` from REMOTE_ADDR and `state`. ASGI passes the original scope. Avoid logging the scope or retaining sensitive data in callbacks. Only configure static sensitive paths because their names appear in events.

The ASGI adapter passes non-HTTP traffic through. WSGI records the first accepted response status and returns the original response iterable with its close behavior intact. Failures before response start can consume allowance without a response event. Each worker and each wrapper has independent counters. Restarts and bucket eviction clear state.
