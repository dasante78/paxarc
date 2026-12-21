// One disposable worker per call. No listener or real app identity.
import {createRequire} from "node:module";
import {RedisGuard,installDecoy} from "../sdk/js/index.js";
const {createClient} = createRequire(import.meta.url)("redis");
const redis = createClient({socket:{path:process.env.PAXARC_TEST_SOCKET,reconnectStrategy:false}, disableOfflineQueue:true});
redis.on("error",()=>{});
await redis.connect();
const {service, secret, commands, mode} = JSON.parse(await new Promise(resolve=>{
  let data=""; process.stdin.on("data",chunk=>data+=chunk).on("end",()=>resolve(data));
}));
const identity = {workspace:"lab-team",account:"member-7",client:"client-9"};
const guard = new RedisGuard({redis,service,secret,actions:["one","two","three","four"],mode,identify:()=>identity});
const path="/lab";
const decoy=installDecoy({path,service,guard,contain:true});
const result=[];
try {
  for (const [op,value] of commands) {
    if (op === "deny") await guard.denied({},value);
    else if (op === "release") result.push(await guard.release(identity));
    else if (op === "report") {
      const res={writeHead(code){this.code=code;},end(){result.push(this.code);}};
      await guard.protect({},res,()=>result.push(200));
    } else {
      const req={url:path,method:"POST",headers:{"x-recovery-action":op,"x-recovery-job":value}};
      const res={writeHead(code){this.code=code;},end(body){result.push([this.code,JSON.parse(body)]);}};
      await decoy(req,res);
    }
  }
  console.log(JSON.stringify(result));
} finally { redis.destroy(); }
