import express from "express";
import { createGuard, type GuardEvent } from "@paxarc/basic";

const app = express();
const guard = createGuard({
  mode: "monitor",
  sensitive: ["/billing"] as const,
  principal: req => req.socket.remoteAddress ?? null,
  denied: () => false,
  sink: async event => { console.log(event.reason); },
});
app.use(guard.middleware);
const history: readonly GuardEvent[] = guard.events;
guard.reset();
// @ts-expect-error Responses from the ownership hook must be synchronous booleans.
createGuard({ denied: async () => false });
// @ts-expect-error Guard events cannot be modified.
history[0].status = 201;

import Fastify from "fastify";
import { installFastify } from "@paxarc/basic/fastify";

const fastify = Fastify();
const fastifyGuard = installFastify(fastify, {
  principal: req => req.raw.socket.remoteAddress ?? null,
});
const fastifyHistory: readonly GuardEvent[] = fastifyGuard.events;
fastifyGuard.reset();

import { SignalSchema, summarize } from "@paxarc/basic/contracts";
import { Pipeline, ReviewInbox, Statistics } from "@paxarc/basic/pipeline";
import { ChatModel, GeminiDecisionModel } from "@paxarc/basic/models";
const inbox = new ReviewInbox();
createGuard({ signalSchema: new SignalSchema([{name:"batch",kind:"bool"}]),
  signalProvider: () => ({ batch: true }), inbox });
const stack = new Pipeline([
  {layer:"1",source:"volume",model:new Statistics()},
  {layer:"1.5",source:"gemini",model:new GeminiDecisionModel(),destination:"remote"},
  {layer:"2",source:"chat",model:new ChatModel("https://example.org/chat","test"),destination:"remote",when:"uncertain"}
]);
inbox.drain(stack).then(rows=>rows.map(summarize));
import { loadRecipe, type Reviewer } from "@paxarc/basic/recipe";
const approved: Reviewer = { layer:"1",model:new Statistics() };
loadRecipe({schema_version:"1.0",strategy:"cascade",timeout:1,max_calls:1,stages:[
  {layer:"1",source:"volume",when:"always"},
]}, {volume:approved});

import { Defense, type Scope } from "@paxarc/basic/adaptive";
import { createReviewer } from "@paxarc/basic/models";
const defense = new Defense("./private/test.sqlite", {mode:"approval",threshold:5});
const operation: Scope = { tenant:"team", actor:"user", operation:"report" };
createGuard({ defense, scope: () => operation, onDefenseEvent(id, event) {
  stack.run(event).then(findings => defense.recommend(id,findings));
} });
const preview = defense.preview(1);
defense.approve(1,{expectedVersion:preview.currentVersion});
defense.setLimit("report",10,{tenant:"team"});
createReviewer({provider:"anthropic",model:"example",localOnly:false});
// @ts-expect-error Scope providers must be synchronous.
createGuard({ defense, scope: async () => operation });

import { Budgeted, ScoredModel } from "@paxarc/basic/models";
import { loadSettings, guardOptions, createPipeline } from "@paxarc/basic/settings";
const settings = loadSettings();
const bounded = new Budgeted(new ScoredModel(s=>s.requests / 100),{calls:3,budget:9,costPerCall:3});
new Pipeline([{source:"scored",layer:"1",model:bounded}]);
createGuard({...guardOptions(settings),defense,scope:()=>operation});
createPipeline(settings);

import { protect, Behavior, Live, RemoteDefense } from "@paxarc/basic";
const login = protect({
  mode:"protect", live:{"/report":new Live(new ScoredModel(({requests})=>requests>2?0.9:0.01),{
    shadow:false, action:"throttle",behavior:new Behavior(),volume:request=>request.path.length,
  })},
});
app.use(login);
login.events.at(-1)?.live?.label;
login.close();
const remote = new RemoteDefense("https://coordinator.invalid",{key:new Uint8Array(32)});
installFastify(fastify,{defense:remote,scope:()=>null,live:new Live({analyze:s=>s.requests>3?"suspicious":"normal"})});
// @ts-expect-error A model cannot invent an enforcement action
new Live({analyze:()=>"normal"},{action:"execute"});

import { ActionGate, type Action } from "@paxarc/basic/actions";
const actions = new ActionGate("./private/actions.sqlite", {
  inference: {window: 300, actor: {tokens: 1000}, tenant: {cost: 200}, approval: true},
});
const task: Action = {...operation, group:"inference", resource:"report:14", delegate:"assistant"};
const usage = {tokens: 200, cost: 20};
const ticket = actions.approve(task, {usage});
const reserved = actions.reserve(task, {authorized:true, usage, ticket});
if (reserved.allowed) actions.settle(reserved.receipt, {tokens:125, cost:15});
// @ts-expect-error Explicit authorization is mandatory.
actions.reserve(task, {ticket});
actions.close();
