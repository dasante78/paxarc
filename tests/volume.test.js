import test from "node:test";
import assert from "node:assert/strict";
import {VolumeMonitor,RedisGuard} from "@paxarc/basic";

const user={account:"private-account",workspace:"private-workspace"};
test("bulk size and count thresholds are independent and content-free",t=>{
  const log=t.mock.method(console,"warn",()=>{});
  const receiver=t.mock.method(globalThis,"fetch",async()=>({status:204}));
  const monitor=new VolumeMonitor({service:"lab",countLimit:3,byteLimit:50,webhook:"https://example.test/"});
  for (const bytesSent of [false,null,"20",-1,0.1,2**51]) monitor.completed({...user,bytesSent});
  monitor.completed({...user,bytesSent:20});
  monitor.completed({...user,workspace:"other",bytesSent:30});
  monitor.completed({...user,account:"other",bytesSent:30});
  monitor.completed({...user,account:"",bytesSent:300});
  assert.equal(log.mock.callCount(),0);
  monitor.completed({...user,bytesSent:30});
  monitor.completed({...user,bytesSent:50});
  for (let i=0;i<3;i++) monitor.completed({workspace:"a",account:"b",bytesSent:0});
  assert.equal(log.mock.callCount(),2);
  assert.equal(receiver.mock.callCount(),2);
  const raw=log.mock.calls[0].arguments[0], row=JSON.parse(raw);
  assert.equal(row.group,monitor.groupId(user));
  assert.equal(row.bytes_sent,50);
  assert.equal(row.count,2);
  assert.equal(row.event,"paxarc.bulk_access");
  assert.equal(receiver.mock.calls[0].arguments[1].body,raw);
  assert.ok(!raw.includes("private"));
});
test("rolling second buckets, cooldown, and limits",t=>{
  const log=t.mock.method(console,"warn",()=>{});
  let at=0;
  t.mock.method(performance,"now",()=>at*1000);
  const monitor=new VolumeMonitor({service:"test",countLimit:2});
  for (at of [0,60,119,120,178,179,179]) monitor.completed({...user,bytesSent:0});
  assert.equal(log.mock.callCount(),2);
  for (const countLimit of [0,true,2**51]) assert.throws(()=>new VolumeMonitor({service:"lab",countLimit}));
  for (const byteLimit of [0,true,2**51]) assert.throws(()=>new VolumeMonitor({service:"lab",byteLimit}));
});
test("Redis unavailability leaves observe alone and refuses protected actions in enforce",async t=>{
  const log=t.mock.method(console,"warn",()=>{});
  const opts={service:"test",actions:["one","two"],threshold:2,identify:()=>({...user,client:"cli"}),
    redis:{eval:async()=>{throw Error("private");}},secret:"a".repeat(64)};
  for (const mode of ["observe","enforce"]) {
    const guard=new RedisGuard({...opts,mode});
    await guard.denied({},"one");
    assert.equal(await guard.blocked({}),mode==="enforce");
    await assert.rejects(()=>guard.release({...user,client:"cli"}));
  }
  assert.equal(log.mock.callCount(),2);
  assert.ok(log.mock.calls.every(c=>!c.arguments[0].includes("private")));
  assert.throws(()=>new RedisGuard({...opts,secret:"wrong"}));
});
