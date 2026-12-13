import type { ReviewLabel } from "./pipeline.js";
import type { SignalSchema, SignalValues } from "./contracts.js";
import type { Reason } from "./common.js";

export type LiveAction = "allow"|"flag"|"block"|"throttle";
export type LiveSignals = SignalValues & {
  readonly requests:number;
  readonly failures:number;
  readonly window:number;
  readonly sensitive:boolean;
};

export interface LiveReviewer {
  readonly remoteRequired?:boolean;
  analyze(signals: LiveSignals,prompt:string,signal:AbortSignal): ReviewLabel|PromiseLike<ReviewLabel>;
}

export interface LiveDecision {
  readonly label: ReviewLabel|"unavailable";
  readonly labels: readonly (ReviewLabel|"unavailable")[];
  readonly action: LiveAction;
  readonly reason: Reason;
  readonly shadow: boolean;
  readonly elapsedMs:number;
  readonly risk:number|null;
  readonly evidence: readonly string[];
  readonly failure: string|null;
}

export class Behavior {
  #private;
  readonly threshold:number;
  readonly history:number;
  readonly learning:number;
  readonly capacity:number;
  constructor(options?:{threshold?:number;history?:number;learning?:number;capacity?:number;clock?:()=>number});
}

export interface LiveOptions<TRequest> {
  action?:LiveAction;
  shadow?: boolean;
  fallback?:LiveAction;
  /** A single deadline in seconds for the whole classification. */
  timeout?:number;
  retry?:number;
  calls?:number;
  concurrency?:number;
  budget?:number;
  costPerCall?:number;
  localOnly?:boolean;
  escalate?:LiveReviewer;
  behavior?:Behavior;
  volume?:(request:TRequest)=>number;
  learn?:(request:TRequest)=>boolean;
  shareBehavior?:boolean;
  schema?:SignalSchema;
  values?:(request:TRequest)=>SignalValues;
}

export class Live<TRequest=unknown> {
  #private;
  readonly action:LiveAction;
  readonly shadow:boolean;
  readonly fallback:LiveAction;
  readonly timeout:number;
  readonly retry:number;
  readonly active:number;
  readonly used:number;
  readonly calls:number;
  readonly concurrency:number;
  readonly budget:number;
  readonly decisions:readonly LiveDecision[];
  constructor(model:LiveReviewer|null,options?:LiveOptions<TRequest>);
}

export class RemoteDefense {
  #private;
  readonly pending:number;
  readonly timeout:number;
  readonly concurrency:number;
  readonly onUnavailable:"deny"|"local";
  constructor(origin:string,options:{key:Uint8Array;timeout?:number;concurrency?:number;onUnavailable?:"deny"|"local"});
}
