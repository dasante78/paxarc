"""Interoperate with the Node SDK using one temporary single-host action ledger."""

import json
import subprocess
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from paxarc import Action, ActionGate, Budget

HERE = Path(__file__).resolve().parent
GROUPS = {
    "exports": Budget(
        60, actor={"records": 4, "unique": 3}, tenant={"bytes": 100}, approval=True
    ),
    "reports": Budget(30, tenant={"requests": 10}),
}
ACTION = Action(
    "tenant-é", "user-2", "send", "exports", "batch-v1", "finance", "helper"
)
DETAILS = {"usage": {"records": 3, "bytes": 60}, "resources": ["résumé", "b", "b"]}
JS = """
import assert from 'node:assert/strict';
import {ActionGate} from './actions.js';
import {readFileSync} from 'node:fs';
const {path,groups,action,ticket,details,setup} = JSON.parse(readFileSync(0,'utf8'));
const gate = new ActionGate(path,groups,{clock:()=>100});
try {
  if (setup) {
    process.stdout.write(JSON.stringify(gate.approve(action,details)));
  } else {
    assert.equal(gate.reserve({...action, destination:'sales'},
      {authorized:true,ticket,...details}).status,403);
    const res = gate.reserve(action,{authorized:true,ticket,...details,resources:['b','résumé']});
    assert.equal(res.status,200);
    assert.equal(gate.reserve(action,{authorized:true,ticket,...details}).status,403);
    assert.equal(gate.usage(action).actor.unique,2);
    process.stdout.write(JSON.stringify(res.receipt));
  }
} finally { gate.close(); }
"""


def node(path, ticket=None):
    message = {
        "path": str(path),
        "groups": {k: asdict(v) for k, v in GROUPS.items()},
        "action": asdict(ACTION),
        "details": DETAILS,
        "ticket": ticket,
        "setup": ticket is None,
    }
    return json.loads(
        subprocess.check_output(
            ["node", "--input-type=module", "-e", JS],
            cwd=HERE,
            input=json.dumps(message),
            text=True,
        )
    )


def main():
    assert (HERE / "actions.sql").read_bytes() == (
        HERE.parent.parent / "paxarc/actions.sql"
    ).read_bytes()
    with TemporaryDirectory() as temp:
        path = Path(temp) / "python-first"
        gate = ActionGate(path, GROUPS, clock=lambda: 100)
        receipt = node(path, gate.approve(ACTION, **DETAILS))
        assert gate.usage(ACTION) == {
            "actor": {"unique": 2, "records": 3},
            "tenant": {"bytes": 60},
        }
        assert gate.settle(receipt, usage={"records": 1, "bytes": 50})
        ticket = gate.approve(ACTION, **DETAILS)
        assert (
            gate.reserve(ACTION, authorized=True, ticket=ticket, **DETAILS).reason
            == "tenant_bytes"
        )
        path = Path(temp) / "node-first"
        ticket = node(path)
        gate = ActionGate(path, GROUPS, clock=lambda: 100)
        assert gate.reserve(ACTION, authorized=True, ticket=ticket, **DETAILS).allowed
        assert not gate.reserve(
            ACTION, authorized=True, ticket=ticket, **DETAILS
        ).allowed
    print("Python and Node shared approvals, usage, settlement and rolling limits.")


if __name__ == "__main__":
    main()
