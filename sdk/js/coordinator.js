// Experimental data-plane protocol shared with paxarc.coordinator.Coordinator.
// No policy administration, automatic retries or user-controlled destinations.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import http from "node:http";
import https from "node:https";

function unavailable() {
  return Object.assign(new Error("Private coordinator unavailable or invalid reply"),{code:"PAXARC_COORDINATOR"});
}

function origin(value) {
  if(typeof value!=="string" || !/^https?:\/\/(?:[A-Za-z0-9.-]+|\[::1\])(?::[1-9]\d{0,4})?\/?$/.test(value)) {
    throw new TypeError("Provide an HTTPS origin or numeric loopback HTTP origin");
  }
  const url=new URL(value);
  if(value.toLowerCase().replace(/\/$/,"")!==url.origin ||
     url.protocol==="http:" && !["127.0.0.1","[::1]"].includes(url.hostname)) {
    throw new TypeError("Use a canonical HTTPS or loopback origin without a default port");
  }
  return url.origin;
}

function tag(key,purpose,...parts) {
  const hmac=createHmac("sha256",key).update(purpose+"\0");
  for(const part of parts) hmac.update(part);
  return hmac.digest();
}

function identity(key,kind,value) {
  if(typeof value!=="string" || !value.trim() || Buffer.byteLength(value)>256 ||
     Buffer.from(value).toString()!==value) throw new TypeError("Invalid coordinator identity");
  return tag(key,kind,value).toString("hex");
}

export class RemoteDefense {
  #key;
  #origin;
  #pending=0;

  constructor(address, {key,timeout=0.25,onUnavailable="deny",concurrency=64}) {
    this.#origin=origin(address);
    if(!(key instanceof Uint8Array) || key.byteLength<32 || key.byteLength>128 ||
      !Number.isFinite(timeout) || timeout<=0 || timeout>5 ||
      !Number.isSafeInteger(concurrency) || concurrency<1 || concurrency>1024 ||
      !["deny","local"].includes(onUnavailable)) {
      throw new TypeError("Expected a private key, timeout, concurrency and an outage policy");
    }
    this.#key=Buffer.from(key);
    this.timeout=timeout;
    this.onUnavailable=onUnavailable;
    this.concurrency=concurrency;
    Object.freeze(this);
  }

  get pending() { return this.#pending; }

  async #post(path,data) {
    if(this.#pending>=this.concurrency) throw unavailable();
    const payload=Buffer.from(JSON.stringify(data));
    const nonce=randomBytes(16).toString("hex");
    const issued=Math.floor(Date.now()/1000);
    const signature=tag(this.#key,"request",path+"\n"+issued+"\n"+nonce+"\n",payload).toString("hex");
    const client=this.#origin.startsWith("https:") ? https : http;
    this.#pending++;
    try {
      return await new Promise((resolve,reject)=>{
        const req=client.request(this.#origin+path,{
          method:"POST",agent:false,signal:AbortSignal.timeout(Math.ceil(this.timeout*1000)),
          headers:{"Content-Type":"application/json","Content-Length":payload.length,
            "X-Paxarc-Time":issued,"X-Paxarc-Nonce":nonce,"X-Paxarc-Signature":signature},
        },reply=>{
          const chunks=[];
          let size=0;
          const received=reply.headers["x-paxarc-signature"];
          reply.once("error",reject);
          if(reply.statusCode!==200 || typeof received!=="string" || !/^[a-f0-9]{64}$/.test(received)) {
            reply.destroy();
            return reject(unavailable());
          }
          reply.on("data",chunk=>{
            if((size+=chunk.length)>4096) {
              reply.destroy();
              reject(unavailable());
            } else chunks.push(chunk);
          });
          reply.once("end",()=>{
            try {
              const raw=Buffer.concat(chunks);
              const expected=tag(this.#key,"response",nonce,raw);
              if(!timingSafeEqual(Buffer.from(received,"hex"),expected)) throw unavailable();
              const parsed=JSON.parse(raw);
              if(!parsed || Object.getPrototypeOf(parsed)!==Object.prototype) throw unavailable();
              resolve(parsed);
            } catch {
              reject(unavailable());
            }
          });
        });
        req.once("error",reject);
        req.end(payload);
      });
    } catch {
      throw unavailable();
    } finally {
      this.#pending--;
    }
  }

  begin(scope,enforce) {
    if(!scope || Object.keys(scope).sort().join(",")!=="actor,operation,tenant" ||
      typeof scope.operation!=="string" || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(scope.operation) ||
      typeof enforce!=="boolean") throw new TypeError("Invalid coordinator scope");
    return this.#attempt({
      tenant:identity(this.#key,"tenant",scope.tenant),
      actor:identity(this.#key,"actor",scope.actor),operation:scope.operation,enforce,
    });
  }

  async #attempt(data) {
    const result=await this.#post("/v1/attempt",data);
    const {reason,retry,token}=result;
    if(Object.keys(result).sort().join(",")!=="reason,retry,token" ||
        typeof token!=="string" || !/^[0-9a-f]{32}$/.test(token) ||
        !["normal","adaptive_block","operation_limit","tenant_limit"].includes(reason) ||
        !Number.isSafeInteger(retry) || retry<0 || retry>3600 || (reason==="normal")!==(retry===0)) {
      throw unavailable();
    }
    let used=false;
    return {reason,retry,record:async (event,window)=>{
      if(used) throw new Error("Already recorded");
      used=true;
      const {status,requests,failures,reason,action,retry}=event;
      const {id}=await this.#post("/v1/outcome",{token,status,requests,failures,reason,action,retry,window});
      if(!Number.isSafeInteger(id) || id<1) throw unavailable();
      return id;
    }};
  }
}
