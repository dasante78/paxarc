import assert from "node:assert/strict";
import test from "node:test";
import http from "node:http";
import { once } from "node:events";
import { randomBytes, createHmac } from "node:crypto";
import { RemoteDefense, Live } from "@paxarc/basic";
import { createEngine } from "../engine.js";

const key=randomBytes(32);
const subject={tenant:"sample-org",actor:"sample-reader",operation:"report"};
const logger={warn(){},error(){}};

async function endpoint(t,handle) {
  const server=http.createServer(async(req,res)=>{
    let body="";
    for await(const chunk of req) body+=chunk;
    const nonce=req.headers["x-paxarc-nonce"];
    const at=req.headers["x-paxarc-time"];
    const sign=(kind,content)=>createHmac("sha256",key).update(kind+"\0"+content).digest("hex");
    assert.equal(req.headers["x-paxarc-signature"],sign("request",req.url+"\n"+at+"\n"+nonce+"\n"+body));
    const send=(response,signature)=>{
      const raw=JSON.stringify(response);
      res.setHeader("X-Paxarc-Signature",signature ?? sign("response",nonce+raw));
      res.end(raw);
    };
    handle(req.url,JSON.parse(body),send,res);
  });
  server.listen(0,"127.0.0.1");
  await once(server,"listening");
  t.after(()=>server.close());
  return "http://127.0.0.1:"+server.address().port;
}

test("coordinator rejects untrusted origins, unsupported options and invalid identity",()=>{
  for(const address of ["http://localhost","https://name@localhost","http://127.1","http://other.invalid",
    "https://host.invalid/foo","https://host.invalid?x=1","http://127.0.0.1:0","http://127.0.0.1#"]) {
    assert.throws(()=>new RemoteDefense(address,{key}));
  }
  const address="https://example.invalid";
  for(const invalid of [{key:Buffer.alloc(2)},{timeout:8},{onUnavailable:"allow"},{concurrency:0}]) {
    assert.throws(()=>new RemoteDefense(address,{key,...invalid}));
  }
  const remote=new RemoteDefense(address,{key});
  assert.throws(()=>remote.begin({...subject,actor:""},true));
  assert.throws(()=>remote.begin({...subject,operation:"/sensitive"},true));
  assert(!JSON.stringify(remote).includes(key.toString("hex")));
});

test("signed coordinator receives minimized metadata and only one outcome",async t=>{
  const received=[];
  const local=await endpoint(t,(path,payload,send)=>{
    received.push(payload);
    send(path==="/v1/attempt"?{token:"a".repeat(32),reason:"tenant_limit",retry:4}:{id:5});
  });
  const remote=new RemoteDefense(local,{key,timeout:2});
  const ticket=await remote.begin(subject,true);
  assert.equal(ticket.retry,4);
  assert.equal(ticket.reason,"tenant_limit");
  const event={actor:"local",route:"/path",signals:{omit:true},status:429,requests:4,failures:0,
    reason:"tenant_limit",action:"block",retry:4};
  assert.equal(await ticket.record(event,60),5);
  await assert.rejects(ticket.record(event,60));
  assert.equal(remote.pending,0);
  assert.equal(received.length,2);
  assert.doesNotMatch(JSON.stringify(received),/sample-|path|local|omit/);
  assert.deepEqual(Object.keys(received[0]).sort(),["actor","enforce","operation","tenant"]);
  assert.deepEqual(Object.keys(received[1]).sort(),["action","failures","reason","requests","retry","status","token","window"]);
});

for(const failure of ["invalid signature","invalid decision","oversized body","redirect","timeout"]) {
  test("coordinator outage policy on "+failure,async t=>{
    const address=await endpoint(t,(_path,_payload,send,res)=>{
      if(failure==="timeout") return;
      if(failure==="redirect") return res.writeHead(302,{Location:"/elsewhere"}).end();
      if(failure==="oversized body") return send({extra:"x".repeat(4096)});
      if(failure==="invalid decision") return send({reason:"normal",retry:2,token:"a".repeat(32)});
      send({reason:"normal",retry:0,token:"a".repeat(32)},"0".repeat(64));
    });
    const live=new Live({analyze:()=>"normal"});
    async function attempt(onUnavailable,mode="protect",denied=false) {
      const defense=new RemoteDefense(address,{key,timeout:failure==="timeout"?0.03:2,onUnavailable});
      const engine=createEngine({mode,defense,scope:()=>subject,denied:()=>denied,logger,live});
      const result=await engine.begin({},"/test","local");
      result.record(result.status || 200);
      return engine.events[0];
    }
    assert.equal((await attempt("deny")).status,503);
    assert.equal((await attempt("deny","monitor")).status,200);
    assert.equal((await attempt("deny","protect",true)).status,403);
    assert.equal(live.used,0);
    assert.equal((await attempt("local")).status,200);
    assert.equal(live.used,1);
  });
}
