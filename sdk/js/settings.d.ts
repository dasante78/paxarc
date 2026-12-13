import type { Mode } from "./common.js";
import type { Pipeline } from "./pipeline.js";

export interface Settings {
  mode:Mode;
  profile:"ai-application"|"api-service"|"cpu-light"|"fastapi-saas"|"hybrid"|"local-fast"|"local-reasoning"|"rules-only";
  provider:"statistics"|"jev"|"gemini"|"compatible"|"ollama"|"openai"|"anthropic";
  model:string|null;
  local_only:boolean;
  max_tokens:number;
  calls:number;
  timeout:number;
  budget:number;
  cost_per_call:number;
}
export function loadSettings(directory?:string):Readonly<Settings>;
export function guardOptions(settings:Partial<Settings>):{mode:Mode;limit:number;failures:number;window:number};
export function createPipeline(settings:Partial<Settings>):Pipeline;
