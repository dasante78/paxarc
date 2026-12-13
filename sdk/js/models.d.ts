import type { ReviewLabel, ReviewModel, ReviewSignals } from "./pipeline.js";

export class ChatModel implements ReviewModel {
  #private;
  constructor(endpoint: string, model: string, options?: { ollama?: boolean; token?: string; maxTokens?: number });
  readonly endpoint: string;
  readonly model: string;
  readonly ollama: boolean;
  readonly remoteRequired: true;
  analyze(signals: ReviewSignals, prompt: string, signal?: AbortSignal): Promise<ReviewLabel>;
}

export class GeminiDecisionModel implements ReviewModel {
  #private;
  constructor(options?: { apiKey?: string });
  readonly remoteRequired: true;
  analyze(signals: ReviewSignals, prompt: string, signal?: AbortSignal): Promise<ReviewLabel>;
}

export class DecisionModel implements ReviewModel {
  #private;
  constructor(options?: { apiKey?: string });
  readonly remoteRequired: true;
  analyze(signals: ReviewSignals, prompt: string, signal?: AbortSignal): Promise<ReviewLabel>;
}

export type ReviewerConfig = { localOnly?: boolean } & (
  { provider?: "statistics" | "jev" | "gemini" } |
  { provider: "openai" | "anthropic" | "ollama" | "compatible"; model?: string; maxTokens?: number }
);
export function createReviewer(config?: ReviewerConfig): ReviewModel;

export class ScoredModel implements ReviewModel {
  #private;
  readonly threshold:number;
  constructor(predict:(signals:ReviewSignals, signal?:AbortSignal)=>number|PromiseLike<number>, options?:{threshold?:number});
  analyze(signals:ReviewSignals,prompt:string,signal?:AbortSignal):Promise<ReviewLabel>;
}
export class Budgeted implements ReviewModel {
  #private;
  readonly calls:number;
  readonly used:number;
  readonly costPerCall:number;
  readonly budget:number;
  readonly remoteRequired:boolean;
  constructor(reviewer:ReviewModel,options:{calls:number;costPerCall?:number;budget?:number});
  analyze(signals:ReviewSignals,prompt:string,signal:AbortSignal):Promise<ReviewLabel>;
}
