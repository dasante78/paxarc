"""Run with python -m flask --app examples.flask_app run."""

from flask import Flask

from paxarc import Policy
from paxarc.adapters import install_flask

app = Flask(__name__)
guard = install_flask(app, Policy(sensitive=("/private",)))


@app.get("/")
def index():
    return {"mode": guard.policy.mode}


@app.get("/private")
def private():
    return {"message": "Sign in first."}, 401
