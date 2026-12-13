import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtempSync, readFileSync, rmSync, chmodSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { Worker } from "node:worker_threads";
import Fastify from "fastify";

const [major,minor] = process.versions.node.split(".").map(Number);
const supported = (major>23 || major===23 && minor>=4 || major===22 && minor>=13) && process.getuid;
const {ActionGate} = supported ? await import("@paxarc/basic/actions") : {};
const check = (name, fn) => test(name, {skip:!supported}, fn);
const action = {tenant:"sample-tenant",actor:"sample-user",group:"data",operation:"list"};
const read = {authorized:true,usage:{records:2,bytes:120},resources:["doc:1","doc:2"]};
const share = {...action,group:"share",operation:"send",delegate:"assistant",resource:"report:9",destination:"team:8"};
const settings = {
  data:{window:10,actor:{records:5,bytes:250,unique:2},tenant:{records:6,unique:3}},
  share:{window:10,approval:true,actor:{requests:1}},
};

function store(t, policies=settings) {
  const dir = mkdtempSync(join(tmpdir(),"pax-actions-"));
  const path = join(dir,"actions.db");
  let now = 10;
  const open = () => {
    const gate = new ActionGate(path,policies,{clock:()=>now});
    t.after(()=>gate.close());
    return gate;
  };
  const gate = open();
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  return {gate, open, path, time:n=>{now=n;}};
}

check("list and export share a rolling budget, while other accounts and tenants remain isolated",t=>{
  const {gate,open,time} = store(t);
  assert.equal(gate.reserve(action,read).status,200);
  time(15);
  const other = open();
  assert.equal(other.reserve({...action,operation:"download"},read).status,200);
  assert.equal(gate.reserve({...action,operation:"export"},read).reason,"actor_records");
  assert.equal(gate.reserve(action,{...read,usage:{records:1,bytes:20}}).reason,"actor_bytes");
  const next = {...action,actor:"colleague"};
  assert.equal(other.reserve(next,{...read,resources:["doc:3","doc:4"]}).reason,"tenant_unique");
  assert.equal(other.reserve(next,{...read,resources:["doc:3","doc:3"]}).status,200);
  assert.equal(other.reserve(next,{...read,resources:["doc:3"]}).reason,"tenant_records");
  assert.equal(other.reserve({...next,tenant:"elsewhere"},read).status,200);
  time(20);
  assert.equal(gate.reserve(action,{...read,resources:["doc:3"]}).reason,"actor_unique");
  assert.equal(gate.reserve(action,read).status,200);
  assert.equal(gate.reserve(action,read).reason,"actor_records");
  time(25);
  assert.equal(gate.reserve(action,{...read,resources:["doc:4"]}).reason,"actor_unique");
  time(30);
  assert.equal(gate.reserve(action,{...read,resources:["doc:4"]}).status,200);
});

check("approval binds the full delegated action, usage and distinct resource set",t=>{
  const {gate,open,path} = store(t,{...settings,data:{...settings.data,approval:true}});
  const a = {...share,group:"data"};
  const args = {usage:read.usage,resources:read.resources};
  const ticket = gate.approve(a,args);
  const other = open();
  for (const field of ["tenant","actor","operation","resource","destination","delegate"]) {
    assert.equal(other.reserve({...a,[field]:"different"},{...read,ticket}).reason,"approval");
  }
  for (const change of [{resources:["doc:1"]},{usage:{records:1,bytes:120}},{ticket:"malformed"}]) {
    assert.equal(gate.reserve(a,{...read,ticket,...change}).reason,"approval");
  }
  assert.equal(gate.reserve(a,{...read,ticket,authorized:false}).reason,"unauthorized");
  const ok = other.reserve(a,{...read,ticket,resources:["doc:2","doc:1","doc:1"]});
  assert.equal(ok.status,200);
  assert.deepEqual(gate.reserve(a,{...read,ticket}),{status:403,reason:"approval",allowed:false,receipt:null});
  for (const value of [a.actor,a.tenant,a.resource,a.destination,a.delegate,ticket,ok.receipt,...read.resources]) {
    assert.equal(readFileSync(path).includes(value),false);
  }
});

check("failed admission preserves a grant, and grants expire exactly at their deadline",t=>{
  const {gate,time} = store(t);
  const use = ticket => gate.reserve(share,{authorized:true,ticket});
  const expired = gate.approve(share,{ttl:1});
  time(11);
  assert.equal(use(expired).reason,"approval");
  assert.equal(use(gate.approve(share)).status,200);
  const ticket = gate.approve(share);
  assert.equal(use(ticket).reason,"actor_requests");
  time(21);
  assert.equal(use(ticket).status,200);
  time(20);
  assert.throws(()=>use(ticket),/clock/);
});

check("reservations cap tokens and cost before dispatch, then release unused amounts once",t=>{
  const {gate,open,time} = store(t,{data:{window:10,actor:{tokens:100},tenant:{cost:50}}});
  const reserve = (tokens,cost,a=action)=>gate.reserve(a,{authorized:true,usage:{tokens,cost}});
  const first = reserve(90,45);
  assert.equal(reserve(11,1).reason,"actor_tokens");
  assert.equal(reserve(1,6,{...action,actor:"other"}).reason,"tenant_cost");
  for (const usage of [{tokens:91,cost:45},{tokens:20},{tokens:20,cost:-1},{tokens:1,cost:1,bytes:10}]) {
    assert.throws(()=>gate.settle(first.receipt,usage));
  }
  assert.equal(open().settle(first.receipt,{tokens:20,cost:5}),true);
  assert.equal(gate.settle(first.receipt,{tokens:0,cost:0}),false);
  const second = reserve(80,45);
  assert.equal(second.status,200);
  time(20);
  assert.equal(gate.settle(second.receipt,{tokens:0,cost:0}),false);
  assert.equal(reserve(100,50).status,200);
});

check("strict authorization, complete measured usage and valid identifiers are required",t=>{
  const {gate,path} = store(t);
  for (const options of [{}, {authorized:1}, {authorized:"false"}, {authorized:true}, {...read,ticket:"wrong"},
      {...read,usage:{records:1}}, {...read,usage:{records:1,bytes:0}}, {...read,resources:Array(2)},
      {...read,resources:Array(1001).fill("doc:1")}, {...read,typo:0}, Object.create(read)]) {
    assert.throws(()=>gate.reserve(action,options));
  }
  for (const change of [{actor:" "},{actor:"\u0000"},{actor:"\udfff"},{actor:"é".repeat(257)},
      {group:"unknown"},{operation:"/read"},{typo:"extra"}]) {
    assert.throws(()=>gate.reserve({...action,...change},read));
  }
  for (const group of [{}, {window:0}, {window:10,actor:{requests:-1}}, {window:10,actor:{token:1}},
      {window:100,actor:{records:1.5}}, {window:10,tenant:{cost:1},approval:"false"}]) {
    assert.throws(()=>new ActionGate(path,{data:group}));
  }
  assert.throws(()=>gate.approve({...share,delegate:""}));
  assert.throws(()=>gate.approve({...share,resource:""}));
  assert.throws(()=>gate.approve(share,{ttl:3601}));
  assert.throws(()=>gate.approve(action,{usage:read.usage,resources:read.resources}));
  assert.throws(()=>gate.reserve(share,{authorized:true,resources:["doc:7"]}));
  assert.equal(gate.reserve(share,{authorized:true}).reason,"approval");
  assert.equal(gate.reserve(action,read).status,200);
});

check("private files, a dedicated database and matching settings are mandatory",t=>{
  const {path} = store(t);
  assert.throws(()=>new ActionGate(path,{data:settings.data}),/settings/);
  chmodSync(path,0o640);
  assert.throws(()=>new ActionGate(path,settings),/owner-only/);
  const other = path+".other";
  writeFileSync(other,"invalid",{mode:0o600});
  assert.throws(()=>new ActionGate(other,settings));
});

check("maximum quantities remain exact and uncapped tenant totals cannot overflow",t=>{
  const max = Number.MAX_SAFE_INTEGER;
  const {gate} = store(t,{data:{window:5,actor:{bytes:max},tenant:{requests:4}}});
  const use = (actor,bytes)=>gate.reserve({...action,actor},{authorized:true,usage:{bytes}});
  assert.equal(use("one",max-1).status,200);
  assert.equal(use("one",2).reason,"actor_bytes");
  assert.equal(use("one",1).status,200);
  assert.equal(use("two",max).status,200);
  assert.equal(use("three",max).status,200);
});

check("concurrent workers cannot both redeem the same grant", async t=>{
  const {gate,path} = store(t);
  const ticket = gate.approve(share);
  const worker = async () => {
    const thread = new Worker(`
      const {workerData:d,parentPort} = require("node:worker_threads");
      import(d.url).then(({ActionGate})=>{
        const gate = new ActionGate(d.path,d.settings,{clock:()=>10});
        const out = gate.reserve(d.share,{authorized:true,ticket:d.ticket});
        gate.close();
        parentPort.postMessage(out.reason);
      });
    `,{eval:true,workerData:{url:new URL("../actions.js",import.meta.url).href,path,settings,share,ticket}});
    return (await once(thread,"message"))[0];
  };
  assert.deepEqual((await Promise.all([worker(),worker()])).sort(),["allowed","approval"]);
});

check("a protected Fastify action runs only once after independent authorization and consent",async t=>{
  const {gate} = store(t);
  const app = Fastify();
  t.after(()=>app.close());
  let sent = 0, authorized = false;
  const ticket = gate.approve(share);
  app.post("/share",async (_request,reply)=>{
    const result = gate.reserve(share,{authorized,ticket});
    if (!result.allowed) return reply.code(result.status).send();
    sent++;
    return {sent};
  });
  const post = () => app.inject({method:"POST",url:"/share"});
  assert.equal((await post()).statusCode,403);
  authorized = true;
  assert.equal((await post()).statusCode,200);
  assert.equal((await post()).statusCode,403);
  assert.equal(sent,1);
});

check("usage reports only configured metrics, updates after settlement and ages out",t=>{
  const {gate,time,open} = store(t);
  const other = open();
  const empty = {actor:{records:0,bytes:0,unique:0},tenant:{records:0,unique:0}};
  assert.deepEqual(gate.usage(action),empty);
  const {receipt} = gate.reserve(action,read);
  assert.deepEqual(other.usage(action),{actor:{records:2,bytes:120,unique:2},tenant:{records:2,unique:2}});
  assert.equal(other.settle("invalid",{}),false);
  assert.equal(other.settle(receipt,{records:1,bytes:50}),true);
  assert.deepEqual(gate.usage(action),{actor:{records:1,bytes:50,unique:2},tenant:{records:1,unique:2}});
  assert.deepEqual(gate.usage(share),{actor:{requests:0},tenant:{}});
  time(20);
  assert.deepEqual(other.usage(action),empty);
});
