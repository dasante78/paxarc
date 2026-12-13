import { join } from "node:path";
import { createRequire } from "node:module";
import { guardOptions } from "./settings.js";
import { liveProvider } from "./live.js";
import { createEngine } from "./engine.js";

// Keep node:sqlite out of ordinary installs on Node 20.
const require = createRequire(import.meta.url);

export function install(options={}) {
  const {settings,adaptive,directory=process.env.PAXARC_HOME || ".paxarc",adaptiveOptions,
    ai,model,localOnly=true,maxTokens,liveOptions,...base}=options;
  const config=settings===undefined?{}:guardOptions(settings,{sensitive:base.sensitive});
  if((ai!==undefined && base.live!==undefined) ||
     (config.live && (ai!==undefined || base.live!==undefined))) {
    throw new TypeError("Choose one inline configuration");
  }
  if(ai!==undefined) {
    if(typeof ai!=="string") throw new TypeError("Expected a provider name");
    base.live=liveProvider(ai,{...liveOptions,model,localOnly,maxTokens});
  } else if(liveOptions!==undefined || model!==undefined || maxTokens!==undefined) {
    throw new TypeError("Pair model and liveOptions with ai");
  }

  let owned;
  if(adaptive!==undefined) {
    if(!["observe","approve","approval","auto"].includes(adaptive) ||
       base.defense!==undefined || typeof base.scope!=="function") {
      throw new TypeError("Pass an adaptive mode with a trusted scope hook, or provide a defense");
    }
    const {Defense}=require("./adaptive.js");
    owned=new Defense(join(directory,"node.sqlite"),{
      ...adaptiveOptions,mode:adaptive==="approve"?"approval":adaptive,
    });
    base.defense=owned;
  } else if(adaptiveOptions!==undefined) {
    throw new TypeError("adaptiveOptions requires an adaptive mode");
  }
  try {
    const setup={...config,...base};
    const engine=createEngine(setup);
    const guard={
      get events(){return engine.events;}, reset:engine.reset,
      defense:setup.defense, live:setup.live,
      close(){if(owned){owned.close();owned=undefined;}},
    };
    return {engine,guard};
  } catch(error) {
    owned?.close();
    throw error;
  }
}
