import assert from "node:assert/strict";
import test from "node:test";
import { ChatModel, DecisionModel, GeminiDecisionModel } from "@paxarc/basic/models";
import { Pipeline } from "@paxarc/basic/pipeline";

const event={requests:121,failures:0,status:429,route:"/private",reason:"rate_limit"};
const local=()=>new ChatModel("http://127.0.0.1:11434/api/chat","example",{ollama:true});
const gemini=()=>new GeminiDecisionModel({apiKey:"fixture"});
const run=model=>new Pipeline([{layer:"1.5",source:"review",model,destination:"remote"}]).run(event);

test("built-ins require remote and reject insecure URLs",()=>{
  for(const model of [local(),gemini()]){
    assert.throws(()=>new Pipeline([{layer:"1.5",source:"review",model}]));
    assert.ok(!JSON.stringify(model).includes("fixture"));
  }
  for (const url of ["http://example.org", "https://name@example.org","file:///example"]) assert.throws(()=>new ChatModel(url,"example"));
});

test("review payloads contain only projected signals and refuse redirects",async t=>{
  const seen=[];
  t.mock.method(globalThis,"fetch",async(url,options)=>{
    const request=JSON.parse(options.body);
    const content=JSON.stringify({label:"uncertain"});
    seen.push([url,options.redirect,options.body.includes("private"),options.signal instanceof AbortSignal]);
    if(request.questions) return Response.json({answers:{label:{type:"choice",choice:"normal"}}});
    if(request.format) return Response.json({message:{content}});
    return Response.json({choices:[{message:{content}}]});
  });
  for(const model of [local(),new ChatModel("https://example.org/chat","test"),gemini()]){
    const [,finding]=await run(model);
    assert.equal(finding.label,model instanceof ChatModel?"uncertain":"normal");
  }
  assert.equal(seen.length,3);
  for(const [,redirect,leaked,signal] of seen) assert.deepEqual([redirect,leaked,signal],["error",false,true]);
});

test("invalid, oversized or failed replies leave the guard finding unchanged",async t=>{
  const responses=[new Response("x".repeat(65537)),Response.json({message:{content:'{"label":"block"}'}}), new Response(null,{status:503})];
  t.mock.method(globalThis,"fetch",async()=>responses.shift());
  for(let i=0;i<3;i++){
    const findings=await run(local());
    assert.deepEqual(findings.map(f=>f.label),["suspicious","unavailable"]);
  }
});

test("Jev uses the fixed TypeSafe destination and approved fields",async t=>{
  const model=new DecisionModel({apiKey:"synthetic"});
  t.mock.method(globalThis,"fetch", async(url,options)=>{
    assert.equal(url,"https://api.typesafe.ai/v1/systemone");
    assert.equal(options.headers.authorization,"Bearer synthetic");
    const body=JSON.parse(options.body);
    assert.equal(body.model,"jev-latest");
    assert.deepEqual(body.state,{requests:121,failures:0,status:429,window:60,sensitive:true});
    assert.equal(body.questions.label.type,"choice");
    return Response.json({answers:{label:{type:"choice",choice:"uncertain"}}});
  });
  assert.equal((await run(model))[1].label,"uncertain");
});
