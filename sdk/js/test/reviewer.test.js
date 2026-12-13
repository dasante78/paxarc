import assert from "node:assert/strict";
import test from "node:test";
import { createReviewer } from "@paxarc/basic/models";
import { Pipeline } from "@paxarc/basic/pipeline";
import { SignalSchema } from "@paxarc/basic/contracts";

const event = {requests:5,failures:0,status:200,route:"/files",reason:"normal"};
const schema = new SignalSchema([
  {name:"records",kind:"int",destinations:["remote"]},
  {name:"team",kind:"str",destinations:["local"]},
]);
const values = {records:2,team:"local-only"};
const content = JSON.stringify({label:"suspicious"});
const review = model=>new Pipeline([
  {source:"synthetic", layer:"2", model, destination:"remote", prompt:"classify"},
]).run(event,{schema,values});

function env(t, entries) {
  for (const [key,value] of Object.entries(entries)) {
    const prior = process.env[key];
    t.after(()=>{ if (prior===undefined) delete process.env[key]; else process.env[key]=prior; });
    if (value===undefined) delete process.env[key]; else process.env[key]=value;
  }
}

test("review provider defaults require explicit opt-in for remote inference",t=>{
  env(t,{OPENAI_API_KEY:undefined, PAXARC_MODEL:undefined, PAXARC_OLLAMA_URL:undefined});
  assert.equal(createReviewer().analyze(event),"normal");
  for (const provider of ["openai","anthropic","compatible","gemini","jev"]) {
    assert.throws(()=>createReviewer({provider}), /localOnly/);
  }
  assert.throws(()=>createReviewer({provider:"ollama",model:"example:cloud"}));
  assert.throws(()=>createReviewer({provider:"ollama",model:"example-cloud"}));
  assert.throws(()=>createReviewer({provider:"openai",localOnly:false,model:"example"}),/key/);
  assert.throws(()=>createReviewer({provider:"ollama"}),/model/);
  assert.throws(()=>createReviewer({provider:"statistics",model:"bad"}));
  assert.throws(()=>createReviewer({provider:"ollama",model:"example",maxTokens:0}));
  assert.throws(()=>createReviewer({provider:"unknown",localOnly:false}));
  assert.throws(()=>createReviewer({provider:"ollama",local_only:false}));
  env(t,{PAXARC_OLLAMA_URL:"https://example.org/api/chat"});
  assert.throws(()=>createReviewer({provider:"ollama",model:"example"}),/loopback/);
});

test("native hosted requests use fixed destinations, dedicated keys and remote projection",async t=>{
  env(t,{OPENAI_API_KEY:"openai-fixture",ANTHROPIC_API_KEY:"anthropic-fixture",PAXARC_MODEL:"example"});
  const seen=[];
  t.mock.method(globalThis,"fetch",async (url,opts)=>{
    seen.push([url,opts]);
    return url.includes("openai.com") ?
      Response.json({status:"completed",output:[{type:"reasoning"},
        {type:"message",content:[{type:"output_text",text:content}]}]}) :
      Response.json({stop_reason:"end_turn",content:[{type:"text",text:content}]});
  });
  for (const provider of ["openai","anthropic"]) {
    const model = createReviewer({provider,localOnly:false,maxTokens:100});
    assert(!JSON.stringify(model).includes("fixture"));
    assert.throws(()=>new Pipeline([{layer:"2",source:"synthetic",model}]));
    assert.equal((await review(model))[1].label,"suspicious");
  }
  assert.deepEqual(seen.map(r=>r[0]),["https://api.openai.com/v1/responses","https://api.anthropic.com/v1/messages"]);
  for (const [,opts] of seen) {
    assert.equal(opts.redirect,"error");
    assert.equal(opts.credentials,"omit");
    assert(!opts.body.includes("fixture"));
    assert(!opts.body.includes(values.team));
    assert(!opts.body.includes("/files"));
    const body = JSON.parse(opts.body);
    assert.equal(body.model,"example");
    assert.equal(JSON.parse(body.input ?? body.messages[0].content).records,2);
  }
  const openai = JSON.parse(seen[0][1].body);
  assert.equal(seen[0][1].headers.authorization,"Bearer openai-fixture");
  assert.equal(openai.max_output_tokens,100);
  assert.equal(openai.text.format.strict,true);
  assert.equal(openai.store,false);
  const claude = JSON.parse(seen[1][1].body);
  assert.equal(seen[1][1].headers["x-api-key"],"anthropic-fixture");
  assert.equal(claude.max_tokens,100);
  assert.deepEqual(claude.output_config.format.schema,openai.text.format.schema);
});

test("incomplete, refused and malformed reviews become unavailable and never grant an allow",async t=>{
  env(t,{ANTHROPIC_API_KEY:"fixture",OPENAI_API_KEY:"fixture",PAXARC_MODEL:"example"});
  const replies=[
    {status:"incomplete",output:[]},
    {status:"completed",output:[{type:"message",content:[{type:"refusal"}]}]},
    {stop_reason:"max_tokens",content:[{type:"text",text:content}]},
    {stop_reason:"end_turn",content:[{type:"text",text:'{"label":"normal","extra":"bad"}'}]},
  ];
  t.mock.method(globalThis,"fetch",async()=>Response.json(replies.shift()));
  for(const provider of ["openai","openai","anthropic","anthropic"]){
    const fs = await review(createReviewer({provider,localOnly:false}));
    assert.deepEqual(fs.map(f=>f.label),["normal","unavailable"]);
  }
  assert.equal(replies.length,0);
});

test("provider factory configures Ollama, compatible, Gemini, and Jev",async t=>{
  env(t,{PAXARC_MODEL:"example",PAXARC_OLLAMA_URL:"http://127.0.0.1:11434/api/chat",
    PAXARC_COMPATIBLE_URL:"https://example.org/chat",PAXARC_COMPATIBLE_KEY:"compat",
    GEMINI_API_KEY:"gem",TYPESAFE_API_KEY:"jev"});
  const seen=[];
  t.mock.method(globalThis,"fetch",async (url,opts)=>{
    const body=JSON.parse(opts.body);
    seen.push([url,body,opts.headers]);
    if(body.questions) return Response.json({answers:{label:{type:"choice",choice:"suspicious"}}});
    return Response.json(body.format?{message:{content}}:{choices:[{message:{content}}]});
  });
  for(const provider of ["ollama","compatible","gemini","jev"]) {
    const model=createReviewer({provider,localOnly:provider==="ollama"});
    assert.equal((await review(model))[1].label,"suspicious");
  }
  assert.equal(seen[0][1].options.num_predict,256);
  assert.equal(seen[0][2].authorization,undefined);
  assert.equal(seen[1][1].max_tokens,256);
  assert.equal(seen[1][2].authorization,"Bearer compat");
  assert.equal(seen[2][2]["x-goog-api-key"],"gem");
  assert.equal(seen[3][2].authorization,"Bearer jev");
});

import { Budgeted, ScoredModel } from "@paxarc/basic/models";
import { loadSettings, createPipeline, guardOptions } from "@paxarc/basic/settings";
import { lstatSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

test("scored model labels confidence and rejects invalid predictors",async()=>{
  for(const [probability,label] of [[1,"suspicious"],[0.9,"suspicious"],[0.5,"uncertain"],[0.1,"normal"],[NaN,"unavailable"]]){
    const classifier=new ScoredModel(()=>probability,{threshold:0.9});
    assert.equal((await review(classifier))[1].label,label);
  }
  for(const threshold of [NaN,0.5,true,1.01]) assert.throws(()=>new ScoredModel(()=>0,{threshold}));
});

test("cost reservation is shared and non-refundable on failure or timeout",async()=>{
  let count=0;
  const failing = {remoteRequired:true,async analyze(){count++;throw new Error("test");}};
  const model=new Budgeted(failing,{calls:10,budget:10,costPerCall:4});
  assert.throws(()=>new Pipeline([{layer:"1",source:"remote",model}]));
  await Promise.all([review(model),review(model),review(model)]);
  assert.equal(model.used,2);
  assert.equal(count,2);
  assert.throws(()=>new Budgeted(failing,{calls:1,budget:5}));
  const timeout = new Budgeted({analyze:()=>new Promise(()=>{})},{calls:1});
  const pipe=new Pipeline([{layer:"2",source:"slow",model:timeout}],{timeout:0.01});
  assert.equal((await pipe.run(event))[1].label,"unavailable");
  assert.equal(timeout.used,1);
  assert.equal((await pipe.run(event))[1].label,"unavailable");
  assert.equal(timeout.used,1);
});

test("shared settings validate file size, fields, providers and explicit environment overrides",async t=>{
  const dir=mkdtempSync(join(tmpdir(),"paxarc-settings-"));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  env(t,{PAXARC_HOME:dir,PAXARC_MODE:"alert",PAXARC_MODEL:undefined,PAXARC_PROVIDER:undefined});
  const write=data=>writeFileSync(join(dir,"settings.json"),JSON.stringify(data));
  write({profile:"ai-application",mode:"protect",calls:1});
  const settings=loadSettings();
  assert(Object.isFrozen(settings));
  assert.deepEqual(guardOptions(settings),{mode:"alert",limit:30,failures:4,window:60});
  const pipe=createPipeline(settings);
  assert.equal((await pipe.run(event))[1].label,"normal");
  assert.equal((await pipe.run(event))[1].label,"unavailable");
  for(const bad of [{profile:"other"},{unknown:true},{timeout:0},{calls:1.2},{model:"x".repeat(9000)},
    {cost_per_call:1},{provider:"openai"},{max_tokens:0},[]]) {
    write(bad);
    assert.throws(()=>loadSettings());
  }
  write({});
  env(t,{PAXARC_PROVIDER:"openai"});
  assert.throws(()=>loadSettings(),/local_only/);
});

test("shipped profile thresholds match Python",()=>{
  const catalog=new URL("../../../paxarc/profiles/",import.meta.url);
  assert.ok(lstatSync(catalog).isDirectory());
  for(const file of readdirSync(catalog).filter(name=>name.endsWith(".json"))) {
    const {id:profile,limit,failures,window}=JSON.parse(readFileSync(new URL(file,catalog),"utf8"));
    assert.deepEqual(guardOptions({profile}),{mode:"monitor",limit,failures,window});
  }
});

test("truncated Ollama and compatible completions ignore partial labels",async t=>{
  env(t,{PAXARC_COMPATIBLE_URL:"https://example.invalid/chat",PAXARC_OLLAMA_URL:undefined});
  const partial=[
    {done:false,message:{content}},
    {done:true,done_reason:"length",message:{content}},
    {choices:[{finish_reason:"length",message:{content}}]},
  ];
  t.mock.method(globalThis,"fetch",async()=>Response.json(partial.shift()));
  for(const provider of ["ollama","ollama","compatible"]) {
    const model=createReviewer({provider,model:"synthetic",localOnly:provider==="ollama"});
    assert.equal((await review(model))[1].label,"unavailable");
  }
});
