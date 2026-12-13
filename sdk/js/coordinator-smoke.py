"""From the repository root, run PYTHONPATH=. python sdk/js/coordinator-smoke.py."""

import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from paxarc import Defense
from paxarc.coordinator import Coordinator, RemoteDefense

CLIENT = """
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Fastify from "fastify";
import { Live, RemoteDefense } from "@paxarc/basic";
import { installFastify } from "@paxarc/basic/fastify";
const key=readFileSync(0);
const app=Fastify();
const defense=new RemoteDefense(process.env.LOCAL_COORDINATOR,{key,timeout:1});
let recorded=0;
const guard=installFastify(app,{
  mode:"protect",defense,
  live:new Live({analyze:()=>"suspicious"}),
  logger:{warn(){},error(){}},
  scope:r=>({tenant:"fiction",actor:r.url==="/other"?"other":"reader",operation:"report"}),
  onDefenseEvent(){recorded++;},
});
app.get("/",async()=>"ok");
app.get("/other",async()=>"ok");
const results=[];
for(const path of ["/","/other"]){
  const result=await app.inject(path);
  results.push(result.statusCode);
}
const deadline=Date.now()+3000;
while(defense.pending && Date.now()<deadline) await new Promise(r=>setTimeout(r,10));
assert.equal(defense.pending,0);
if(results[0]!==503) assert.equal(recorded,2);
console.log(results.join(","));
await app.close();
"""


def exercise(address, directory):
    key = secrets.token_bytes(32)
    state = Defense(Path(directory) / "coordinator.sqlite", threshold=2)
    sock = socket.socket()
    sock.bind((address, 0))
    origin = f"http://{address}:{sock.getsockname()[1]}"
    config = uvicorn.Config(
        Coordinator(state, key=key), log_level="error", proxy_headers=False
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )

    def node(secret):
        return subprocess.check_output(
            ["node", "--input-type=module", "-e", CLIENT],
            cwd=Path(__file__).resolve().parent,
            input=secret,
            env={**os.environ, "LOCAL_COORDINATOR": origin},
            timeout=12,
        ).strip()

    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert node(key) == b"200,200"
        assert all(event["reason"] == "live_shadow" for event in state.events())
        state.set_limit("report", 1, expected_version=0)
        client = RemoteDefense(origin, key=key)
        ticket = client.before(
            {"tenant": "fiction", "actor": "reader", "operation": "report"},
            enforce=True,
        )
        assert ticket["reason"] == "operation_limit"
        assert node(key) == b"429,429"
        state.set_limit("report", None, expected_version=1)
        assert node(key) == b"200,200"
        first = min(state.incidents(), key=lambda row: row["id"])
        state.approve(first["id"], expected_version=2)
        assert node(key) == b"429,200"
        state.rollback(first["id"], expected_version=3)
        assert node(key) == b"200,200"
        assert node(secrets.token_bytes(32)) == b"503,503"
        print(
            "Signed Node/Python decisions, caps, approval, rollback and outage passed"
        )
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise("127.0.0.1", tmp)
