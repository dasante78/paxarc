import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import test from "node:test";
import express from "express";
import Fastify from "fastify";
import { Behavior, Live, protect } from "@paxarc/basic";
import { installFastify } from "@paxarc/basic/fastify";
import { SignalSchema } from "@paxarc/basic/contracts";
import { guardOptions } from "@paxarc/basic/settings";
import { ScoredModel } from "@paxarc/basic/models";
import { createEngine } from "../engine.js";

const logger={warn(){},error(){}};
const normal={analyze:()=>"normal"};
const suspicious={analyze:()=>"suspicious"};
const doubtful={analyze:()=>"uncertain"};
function setup(live,options={}) {
  const engine=createEngine({live,logger,mode:"protect",...options});
  return async (request={},path="/report",appStatus=200)=>{
    const decision=await engine.begin(request,path,"fictional");
    decision.record(decision.status || appStatus);
    return engine.events.at(-1);
  };
}

test("Express middleware checks an exact path before app code and preserves other endpoints",async t=>{
  const app=express();
  const live=new Live(new ScoredModel(({requests})=>requests>2?0.95:0.01),{
    shadow:false,action:"throttle",retry:8,
  });
  const gate=protect({mode:"protect",sensitive:["/report"],live:{"/report":live},logger});
  app.use(gate);
  let calls=0;
  app.get("/report",(_req,res)=>{calls++;res.end();});
  app.get("/health",(_req,res)=>res.end());
  const server=app.listen(0,"127.0.0.1");
  await once(server,"listening");
  t.after(()=>server.close());
  const get=path=>fetch("http://127.0.0.1:"+server.address().port+path);
  assert.equal((await get("/report?ignored=1")).status,200);
  assert.equal((await get("/report")).status,200);
  const blocked=await get("/report");
  assert.equal(blocked.status,429);
  assert.equal(blocked.headers.get("retry-after"),"8");
  assert.equal(blocked.headers.get("cache-control"),"no-store");
  assert.equal((await get("/health")).status,200);
  assert.equal(calls,2);
  assert.equal(live.used,3);
  assert.equal(gate.events[2].reason,"live_throttle");
  assert.equal(gate.events[3].live,undefined);
});

test("Fastify hooks classify before handlers and support live settings",async t=>{
  const app=Fastify();
  t.after(()=>app.close());
  const guard=installFastify(app,{logger,sensitive:["/"],settings:{mode:"protect",inline:"enforce",
    provider:"statistics",action:"block",latency_ms:250,calls:1,fallback:"throttle"}});
  let calls=0;
  app.get("/",async()=>({calls:++calls}));
  assert.equal((await app.inject("/")).statusCode,200);
  assert.equal((await app.inject("/")).statusCode,429);
  assert.equal(calls,1);
  assert.equal(guard.events.at(-1).live.failure,"budget");
  assert.equal(guard.live["/"].used,1);
});

for(const [label,options,expected] of [
  ["suspicious",{},[200,"live_shadow","flag"]],
  ["suspicious",{shadow:false},[200,"live_flag","flag"]],
  ["suspicious",{action:"block",shadow:false},[403,"live_block","block"]],
  ["suspicious",{action:"allow",shadow:false},[200,"normal","allow"]],
  ["uncertain",{fallback:"block",shadow:true},[200,"live_unavailable","flag"]],
  ["uncertain",{fallback:"throttle",shadow:false},[429,"live_throttle","block"]],
  ["malformed",{fallback:"flag",shadow:false},[200,"live_unavailable","flag"]],
  ["normal",{action:"block",shadow:false},[200,"normal","allow"]],
]) {
  test(label+" "+JSON.stringify(options),async()=>{
    const live=new Live({analyze:()=>label},options);
    const event=await setup(live)();
    assert.deepEqual([event.status,event.reason,event.action],expected);
    assert.equal(live.decisions.length,1);
    assert(Object.isFrozen(event.live));
    assert(Object.isFrozen(event.live.labels));
    assert.equal(live.decisions[0].label,label==="malformed"?"unavailable":label);
  });
}

test("existing denials, volume and holds win without model calls",async()=>{
  const live=new Live(normal);
  assert.equal((await setup(live,{denied:()=>true})()).status,403);
  const volume=setup(live,{limit:1});
  await volume();
  assert.equal((await volume()).status,429);
  const defense={begin:()=>({reason:"adaptive_block",retry:33,record(){}})};
  assert.equal((await setup(live,{defense,scope:()=>({})})()).status,429);
  assert.equal(live.used,1);
  for(const mode of ["monitor","alert"]) {
    const r=await setup(new Live(suspicious,{shadow:false,action:"block"}),{mode})();
    assert.equal(r.action,"would_block");
    assert.equal(r.status,200);
  }
});

test("approved custom fields and escalation stay separate from identity and raw requests",async()=>{
  const seen=[];
  const inspect=remoteRequired=>({
    remoteRequired,analyze(signals){seen.push(signals);return remoteRequired?"suspicious":"uncertain";},
  });
  const schema=new SignalSchema([
    {name:"batch",kind:"bool"},{name:"scheduled",kind:"bool",destinations:["remote"]},
  ]);
  const live=new Live(inspect(false),{
    schema,values:()=>({batch:false,scheduled:true}),behavior:new Behavior(),
    escalate:inspect(true),localOnly:false,action:"block",shadow:false,
  });
  const result=await setup(live,{principal:()=>"private-user",sensitive:["/report"]})({secret:"private-value"});
  assert.equal(result.status,403);
  assert.deepEqual(result.live.labels,["uncertain","suspicious"]);
  assert.equal(seen[0].batch,false);
  assert.equal(seen[0].risk,0);
  assert.equal(seen[0].scheduled,undefined);
  assert.deepEqual(seen[1],{requests:1,failures:0,window:60,sensitive:true,scheduled:true});
  assert.doesNotMatch(JSON.stringify([seen,live.decisions]),/report|private-|secret/);
  assert.throws(()=>new Live(inspect(true)),/localOnly/);
  assert.throws(()=>new Live(doubtful,{escalate:inspect(true)}),/localOnly/);
  const changed=inspect(false);
  const restricted=new Live(changed);
  changed.remoteRequired=true;
  assert.equal((await setup(restricted)()).live.failure,"destination");
});

test("incomplete context, failures and budget exhaustion use fallback without logging private exception text",async()=>{
  const failure=new Live({analyze:()=>{throw new Error("private");}},{fallback:"block",shadow:false});
  const first=await setup(failure)();
  assert.equal(first.status,403);
  assert.equal(first.live.failure,"provider");
  assert(!JSON.stringify(first).includes("private"));
  const invalid=new Live(normal,{behavior:new Behavior(),volume:()=>NaN});
  assert.equal((await setup(invalid)()).live.failure,"context");
  assert.equal(invalid.used,0);
  const costly=new Live(doubtful,{escalate:normal,costPerCall:3,budget:5,calls:5});
  assert.equal((await setup(costly)()).live.failure,"budget");
  assert.equal(costly.used,1);
});

test("timed-out work stays charged and occupies capacity until it settles",async()=>{
  let complete,signal;
  const live=new Live({analyze(_s,_p,s){signal=s;return new Promise(resolve=>{complete=resolve;});}},
    {timeout:0.015,concurrency:1,fallback:"throttle",shadow:false});
  const send=setup(live);
  assert.equal((await send()).live.failure,"timeout");
  assert(signal.aborted);
  assert.equal(live.active,1);
  assert.equal((await send()).live.failure,"busy");
  assert.equal(live.used,1);
  complete("normal");
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(live.active,0);
});

test("trusted successful examples teach UTC and volume while anomalies, errors and exclusions stay isolated",async()=>{
  let now=0;
  const behavior=new Behavior({learning:2,history:8,clock:()=>now});
  const sent=[];
  const live=new Live({analyze:s=>{sent.push(s);return s.risk>=40?"suspicious":"normal";}},{
    behavior,volume:r=>r.volume,learn:r=>r.trusted!==false,shadow:false,action:"block",
  });
  const send=setup(live,{principal:r=>r.id});
  const alice={id:"alice",volume:10};
  await send(alice);
  await send({...alice,trusted:false});
  await send(alice,"/report",500);
  await send(alice);
  const anomaly=await send({...alice,volume:1000});
  assert.equal(sent[3].samples,1);
  assert.equal(anomaly.status,403);
  assert.deepEqual(anomaly.live.evidence,["unusual_volume"]);
  await send(alice);
  assert.equal(sent.at(-1).historical_risk,1);
  assert.equal(sent.at(-1).samples,2);
  await send({...alice,id:"bob"});
  assert.equal(sent.at(-1).samples,0);
  assert.equal(sent.at(-1).tenant_rate,4);
  now=86400+3600;
  const odd=await send(alice);
  assert.deepEqual(odd.live.evidence,["unusual_hour","unusual_day"]);
  const again=await send(alice);
  assert.equal(again.live.risk,35);
  assert.equal(sent.at(-1).samples,3);
});

test("behavior correlates actor activity across mapped operations and separates tenants",async()=>{
  const behavior=new Behavior({learning:2});
  const live=new Live(null,{behavior});
  const defense={begin:()=>({reason:"normal",retry:0,record:()=>1})};
  const send=setup(live,{scope:r=>r,defense});
  const target={actor:"member",tenant:"blue",operation:"report"};
  await send(target);
  await send(target);
  await send({...target,operation:"download"});
  const sequence=await send(target);
  assert.deepEqual(sequence.live.evidence,["unusual_sequence"]);
  assert.equal((await send({...target,tenant:"red"})).live.risk,0);
  assert.equal(live.used,0);
});

test("configuration rejects unsafe, ambiguous and malformed settings",()=>{
  for(const invalid of [{timeout:0},{maxCall:4},{shadow:"false"},{retry:0},{budget:1},{action:"execute"},
    {calls:-1},{fallback:"enable"},{values:()=>({})},{volume:()=>2},{escalate:"unknown"}]) {
    assert.throws(()=>new Live(normal,invalid));
  }
  for(const invalid of [{inline:"yes"},{fallback:true},{latency_ms:0},{action:"execute"}]) {
    assert.throws(()=>guardOptions(invalid));
  }
  assert.throws(()=>new Behavior({history:3,learning:4}));
  assert.throws(()=>new Live(null));
  assert.throws(()=>protect({settings:{inline:"enforce"}}));
  assert.throws(()=>protect({ai:"statistics",live:new Live(normal)}));
  assert.throws(()=>protect({adaptive:"approve"}));
  assert.throws(()=>protect({ai:"openai"}));
  assert.throws(()=>protect({live:{"bad":new Live(normal)}}));
});

const [major,minor]=process.versions.node.split(".").map(Number);
test("one-call adaptive setup creates a private Node store and preserves active holds",{
  skip:!process.getuid || !(major>23 || major===23 && minor>=4 || major===22 && minor>=13),
},async t=>{
  const directory=mkdtempSync(join(tmpdir(),"paxarc-one-call-"));
  t.after(()=>rmSync(directory,{force:true,recursive:true}));
  const settings={mode:"protect",ai:"behavior",directory,scope:()=>({actor:"demo",tenant:"team",operation:"report"}),
    adaptive:"approve",adaptiveOptions:{threshold:1},logger};
  const app=Fastify();
  const guard=installFastify(app,settings);
  app.get("/",async()=>"ok");
  assert.equal((await app.inject("/")).statusCode,200);
  guard.defense.approve(1);
  await app.close();
  const next=Fastify();
  const second=installFastify(next,settings);
  next.get("/",async()=>"ok");
  assert.equal((await next.inject("/")).statusCode,429);
  assert.equal(second.live.decisions.length,0);
  await next.close();
});

test("auth failures take precedence over live flags but preserve review detail",async()=>{
  const live=new Live(suspicious);
  const send=setup(live,{failures:1});
  const first=await send({},"/",401);
  assert.equal(first.reason,"auth_failure");
  assert.equal(first.live.reason,"live_shadow");
  assert.equal((await send({},"/")).reason,"auth_limit");
});

test("live-only scopes isolate trusted accounts and support behavior without SQLite",async()=>{
  const live=new Live(null,{behavior:new Behavior({learning:2}),volume:r=>r.volume});
  const send=setup(live,{scope:r=>({tenant:r.team,actor:"demo",operation:"report"})});
  await send({volume:10,team:"a"});
  await send({volume:10,team:"a"});
  assert.equal((await send({volume:200,team:"b"})).live.risk,0);
  assert.equal((await send({volume:200,team:"a"})).live.risk,40);
});

test("background reviewers treat outages as unavailable and skip flagged-only escalation",async()=>{
  const { Pipeline }=await import("@paxarc/basic/pipeline");
  const pipeline=new Pipeline([{layer:"1",source:"local",model:suspicious,when:"flagged"}]);
  for(const reason of ["coordinator_unavailable","live_unavailable"]) {
    const findings=await pipeline.run({route:"*",reason,status:503,requests:1,failures:0});
    assert.deepEqual(findings.map(item=>item.label),["unavailable","skipped"]);
  }
});
