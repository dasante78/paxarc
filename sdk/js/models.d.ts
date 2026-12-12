import type { ReviewLabel, ReviewModel, ReviewSignals } from "./pipeline.js";

export class ChatModel implements ReviewModel {
  #private;
  constructor(endpoint: string, model: string, options?: { ollama?: boolean; token?: string });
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
