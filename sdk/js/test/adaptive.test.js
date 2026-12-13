import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtempSync, readFileSync, rmSync, chmodSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import express from "express";
import Fastify from "fastify";
import { createGuard } from "@paxarc/basic";
import { installFastify } from "@paxarc/basic/fastify";
import { Pipeline } from "@paxarc/basic/pipeline";
import { finding } from "@paxarc/basic/contracts";
import { createEngine } from "../engine.js";

const [major,minor] = process.versions.node.split(".").map(Number);
const supported = (major>23 || major===23 && minor>=4 || major===22 && minor>=13) && process.getuid;
const { Defense } = supported ? await import("@paxarc/basic/adaptive") : {};
const check = (name, fn) => test(name, { skip:!supported }, fn);
const subject = {tenant:"example-tenant",actor:"synthetic-account",operation:"export"};
const logger = {warn(){},error:assert.fail};

function fixture(t,options={}) {
  let now = 0;
  const dir = mkdtempSync(join(tmpdir(),"paxarc-"));
  const path = join(dir,"private","state.sqlite");
  const stores = new Set();
  function open() {
    const d = new Defense(path,{threshold:2, ...options, clock:()=>now});
    stores.add(d);
    return d;
  }
  const defense = open();
  t.after(()=>{
    for (const d of stores) d.close();
    rmSync(dir,{force:true,recursive:true});
  });
  return {dir,path,defense,open,time:n=>{now=n;},close:d=>{d.close();stores.delete(d);}};
}

function client(defense, options={}) {
  const engine = createEngine({mode:"protect",defense,scope:req=>req,logger,...options});
  return (scope=subject, response=200)=>{
    const step = engine.begin(scope,"/documents","local");
    step.record(step.status || response);
    return engine.events.at(-1);
  };
}

check("synthetic export, preview and operator approval are isolated, persistent and reversible", t=>{
  const {defense,open,close,path} = fixture(t);
  const run = client(defense);
  assert.equal(run().status,200);
  assert.equal(run().status,200);
  const [incident] = defense.incidents();
  assert.equal(incident.state,"pending");
  assert.equal(incident.count,2);
  assert.equal(incident.eventId,2);
  const preview = defense.preview(incident.id);
  assert.equal(preview.wouldBlock,2);
  assert.equal(preview.successful,2);
  assert.equal(defense.status().active,0);
  defense.approve(incident.id,{expectedVersion:preview.currentVersion});
  assert.throws(()=>defense.approve(incident.id));
  close(defense);
  const second = open();
  const run2 = client(second);
  assert.equal(run2().reason,"adaptive_block");
  for (const other of [{tenant:"other"},{actor:"other"},{operation:"receipts"}]) {
    assert.equal(run2({...subject,...other}).status,200);
  }
  assert.equal(client(second,{mode:"monitor"})().action,"would_block");
  assert.equal(client(second,{mode:"alert"})().status,200);
  assert.equal(client(second,{denied:()=>true})().status,403);
  const result = second.rollback(incident.id);
  assert.equal(result.state,"rolled_back");
  assert.equal(run2().status,200);
  assert.deepEqual(second.history().map(e=>e.action),["rolled_back","active","pending"]);
  assert.equal(second.incidents().length,1);
  for (const value of [subject.tenant,subject.actor,"/documents"]) {
    assert(!readFileSync(path).includes(value));
  }
});

check("independent connections enforce dynamic limits, aggregate tenants and reject stale writes", t=>{
  const {defense,open,time}=fixture(t,{threshold:50,window:30});
  const other = open();
  const a = client(defense);
  const b = client(other);
  const bob = {...subject,actor:"bob"};
  a();
  b(bob);
  const first = defense.setLimit("export",2,{tenant:subject.tenant});
  assert.equal(b(bob).reason,"tenant_limit");
  assert.equal(a({...subject,tenant:"different"}).status,200);
  assert.equal(b({...subject,operation:"files"}).status,200);
  assert.equal(other.status().version,first.version);
  assert.throws(()=>other.setLimit("export",4,{expectedVersion:first.version-1}));
  const removed = other.setLimit("export",null,{expectedVersion:first.version,tenant:subject.tenant});
  assert(removed.version>first.version);
  assert.equal(defense.history()[0].previousCap,2);
  assert.equal(a().status,200);
  const {tenant,actor} = subject;
  defense.setLimit("export",2,{tenant,actor});
  assert.equal(b().reason,"operation_limit");
  assert.equal(b(bob).status,200);
  other.setLimit("export",1);
  assert.equal(a(bob).reason,"operation_limit");
  assert.equal(defense.rules().length,2);
  time(30);
  assert.equal(b().status,200);
  assert.equal(a().reason,"operation_limit");
});

check("a later model flag requests review even in auto mode and cannot change a response",async t=>{
  const {defense}=fixture(t,{mode:"auto",threshold:100});
  let review;
  const pipeline = new Pipeline([{layer:"2",source:"example",model:{analyze:()=>"suspicious"}}]);
  const run = client(defense,{onDefenseEvent(id,event){ review=pipeline.run(event).then(fs=>defense.recommend(id,fs)); }});
  const event = run();
  const proposal = await review;
  assert.equal(event.status,200);
  assert.equal(proposal.reason,"review");
  assert.equal(proposal.state,"pending");
  assert.equal(run().status,200);
  assert.equal((await review).id,proposal.id);
  assert.equal(defense.status().active,0);
  assert.equal(defense.recommend(1,[finding({layer:"0",label:"suspicious",source:"guard"})]),null);
  assert.equal(defense.recommend(1,[finding({layer:"1",label:"unavailable",source:"model"})]),null);
  assert.throws(()=>defense.recommend(1,[{label:"suspicious"}]));
  defense.setLimit("another",10);
  assert.throws(()=>defense.approve(proposal.id,{expectedVersion:proposal.version}));
  defense.reject(proposal.id);
  assert.throws(()=>defense.approve(proposal.id));
});

check("time-limited automatic responses trigger on successful volume only",t=>{
  const {defense,time}=fixture(t,{mode:"auto",ttl:4});
  const run = client(defense);
  run(subject,404);
  run(subject,500);
  assert.equal(defense.incidents().length,0);
  assert.equal(run().status,200);
  assert.equal(run().status,200);
  assert.equal(defense.status().active,1);
  time(1);
  assert.equal(run().retry,3);
  time(4);
  assert.equal(run().status,200);
  assert.equal(defense.incidents()[0].state,"expired");
  assert.equal(defense.status().active,0);
  assert.equal(run().status,200);
});

check("observe and monitor cannot auto activate", t=>{
  const observe = fixture(t,{mode:"observe",threshold:1}).defense;
  client(observe)();
  assert.equal(observe.incidents()[0].state,"observed");
  assert.throws(()=>observe.approve(1));
  const monitor = fixture(t,{mode:"auto",threshold:1}).defense;
  client(monitor,{mode:"monitor"})();
  assert.equal(monitor.status().active,0);
  assert.equal(monitor.incidents()[0].state,"pending");
});

check("completion order, expiry and baseline use the assigned window", t=>{
  const {defense,time}=fixture(t,{mode:"auto",threshold:20,window:10,retention:200});
  const guard = createEngine({defense,scope:()=>subject,mode:"protect",logger});
  const late = guard.begin({},"/documents","local");
  const run=client(defense);
  for (const now of [0,10,20]) { time(now); run(); }
  time(30);
  late.record(200);
  run(); run(); run();
  assert.equal(defense.incidents().length,0);
  run();
  const [row] = defense.incidents();
  assert.equal(row.state,"pending");
  assert.equal(row.reason,"baseline");
  assert.equal(row.baseline,1);
  assert.equal(row.count,4);
  time(230);
  assert.equal(defense.events().length,0);
  assert.equal(defense.status().pending,0);
  assert.equal(defense.incidents().length,0);
});

check("no overlapping approvals or stale review actions", t=>{
  const {defense,time}=fixture(t,{window:30,threshold:1,ttl:120,retention:86400});
  const run=client(defense);
  run(); time(30); run(); defense.approve(2);
  assert.throws(()=>defense.approve(1));
  const denied = run();
  assert.equal(denied.status,429);
  const flags = [finding({layer:"1",source:"example",label:"suspicious"})];
  assert.equal(defense.recommend(defense.events()[0].id,flags),null);
  time(3700);
  assert.equal(defense.recommend(1,flags),null);
  assert.throws(()=>defense.approve(1));
  assert.equal(defense.status().active,0);
  assert.equal(defense.status().pending,0);
});

check("startup and trusted hooks reject unsafe settings and invalid scopes", t=>{
  const {dir,path,defense}=fixture(t);
  for (const options of [{threshold:0},{mode:"active"},{window:1.5},{retention:2},{typo:true},{ttl:4000}]) {
    assert.throws(()=>new Defense(path,options));
  }
  assert.throws(()=>new Defense(path,{threshold:10}),/settings/);
  assert.throws(()=>createEngine({defense}));
  assert.throws(()=>createEngine({scope:()=>null}));
  assert.throws(()=>client(defense,{scope:async()=>subject})());
  assert.throws(()=>client(defense)({...subject,actor:""}));
  assert.throws(()=>client(defense)({...subject,operation:"/path"}));
  assert.throws(()=>defense.setLimit("export",2,{actor:"alone"}));
  assert.equal(client(defense,{scope:()=>null})().status,200);
  assert.equal(defense.events().length,0);
  const link = join(dir,"link");
  symlinkSync(path,link);
  assert.throws(()=>new Defense(link));
  const file = join(dir,"private.sqlite");
  writeFileSync(file,"unrelated",{mode:0o600});
  assert.throws(()=>new Defense(file));
  assert.equal(readFileSync(file,"utf8"),"unrelated");
  chmodSync(dir,0o755);
  assert.throws(()=>new Defense(join(dir,"bad.sqlite")),/owner-only/);
});

check("Express and Fastify preserve responses and share the same opt-in hold",async t=>{
  const {defense}=fixture(t,{threshold:1});
  const options = {mode:"protect",defense,scope:()=>subject,logger};
  const expressApp=express();
  expressApp.use(createGuard(options).middleware);
  expressApp.get("/documents",(_,res)=>res.sendStatus(200));
  const server = expressApp.listen(0,"127.0.0.1");
  await once(server,"listening");
  t.after(()=>new Promise(resolve=>server.close(resolve)));
  const get=()=>fetch("http://127.0.0.1:"+server.address().port+"/documents");
  assert.equal((await get()).status,200);
  defense.approve(1);
  assert.equal((await get()).status,429);
  const fastify=Fastify();
  t.after(()=>fastify.close());
  installFastify(fastify,options);
  fastify.get("/documents",async()=>"ok");
  const blocked=await fastify.inject("/documents");
  assert.equal(blocked.statusCode,429);
  assert.equal(blocked.headers["retry-after"],"120");
  defense.rollback(1);
  assert.equal((await fastify.inject("/documents")).statusCode,200);
});

check("only deterministic volume can promote a pending review and a rejection is respected", t=>{
  const {defense}=fixture(t,{mode:"auto",threshold:2});
  const run=client(defense);
  const findings=[finding({layer:"2",source:"example",label:"suspicious"})];
  run();
  const proposal=defense.recommend(1,findings);
  assert.equal(proposal.state,"pending");
  assert.equal(run().status,200);
  assert.equal(run().status,429);
  assert.equal(defense.preview(proposal.id).reason,"volume");
  assert.equal(defense.preview(proposal.id).eventId,2);
  const other={...subject,actor:"another"};
  run(other);
  const reject=defense.recommend(4,findings);
  assert.throws(()=>defense.reject(reject.id,{expected_version:1}));
  defense.reject(reject.id);
  assert.equal(run(other).status,200);
  assert.equal(run(other).status,200);
  assert.equal(defense.preview(reject.id).state,"rejected");
  assert.throws(()=>client(defense,{scope:()=>undefined})());
});

check("a proposed per-window cap can replace a full hold and expires across workers",t=>{
  const {defense,open,time}=fixture(t,{window:10,ttl:30});
  const run=client(defense);
  run();run();run();
  assert.equal(defense.preview(1).wouldBlock,3);
  const impact=defense.preview(1,{cap:2});
  assert.equal(impact.wouldBlock,1);
  assert.equal(impact.successful,1);
  assert.throws(()=>defense.approve(1,{cap:0}));
  defense.approve(1,{expectedVersion:impact.currentVersion,cap:2});
  const second=open();
  const request=client(second);
  assert.equal(request().reason,"operation_limit");
  time(10);
  assert.equal(request().status,200);
  assert.equal(request().status,200);
  assert.equal(request().reason,"operation_limit");
  assert.equal(second.preview(1).cap,2);
  assert.deepEqual(second.preview(1).outcomes,{observed:4,served:2,stopped:2});
  assert.equal(request({...subject,actor:"other"}).status,200);
  time(30);
  assert.equal(request().status,200);
  assert.equal(defense.history()[0].action,"expired");
  assert.equal(defense.history()[0].cap,2);
});

check("rollback checks version and later edits on the same scope",t=>{
  const {defense}=fixture(t);
  const first=defense.setLimit("export",5);
  const edit=defense.history()[0];
  const second=defense.setLimit("export",2,{expectedVersion:first.version});
  const revised=defense.history()[0];
  assert.throws(()=>defense.undoLimit(edit.id,{expectedVersion:second.version}),/superseded/);
  assert.throws(()=>defense.undoLimit(revised.id,{expectedVersion:first.version}),/changed/);
  assert.throws(()=>defense.undoLimit(revised.id));
  const result=defense.undoLimit(revised.id,{expectedVersion:second.version});
  assert.equal(result.restored,5);
  assert.equal(defense.rules()[0].cap,5);
});

check("storage ceiling persists across workers, delayed suggestions expire from event time",t=>{
  const {defense,open,time}=fixture(t,{threshold:10});
  assert.equal(defense.storage().schema,1);
  assert.equal(defense.storage().maxMb,512);
  assert.throws(()=>defense.storage(0));
  assert(defense.storage(10).bytes>0);
  assert.equal(open().storage().maxMb,10);
  client(defense)();
  time(3000);
  const review=finding({layer:"1",label:"suspicious",source:"local"});
  const suggestion=defense.recommend(1,[review]);
  assert.equal(suggestion.expires,3600);
  time(3601);
  assert.equal(defense.preview(1).state,"expired");
});
