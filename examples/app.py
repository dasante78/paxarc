from fastapi import FastAPI

from paxarc import Policy, protect

app = FastAPI()
guard = protect(app, Policy.from_profile("fastapi-saas", sensitive=("/billing",)))


@app.get("/billing", status_code=401)
async def billing():
    return {"message": "Example response. Sign in first."}


@app.get("/")
async def index():
    return {"monitoring": True}
