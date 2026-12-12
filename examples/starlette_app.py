"""Run with uvicorn examples.starlette_app:app --no-proxy-headers."""

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from paxarc import Policy, protect


async def index(request):
    return JSONResponse({"mode": guard.policy.mode})


async def private(request):
    return JSONResponse({"message": "Sign in first."}, status_code=401)


app = Starlette(routes=[Route("/", index), Route("/private", private)])
guard = protect(app, Policy(sensitive=("/private",)))
