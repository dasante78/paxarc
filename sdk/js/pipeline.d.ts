import type { Finding, Label, Layer, SignalSchema, SignalValues } from "./contracts.js";

export interface ReviewEvent {
  readonly requests: number;
  readonly failures: number;
  readonly status: number;
  readonly route: string;
  readonly reason: string;
}

export type ReviewSignals = SignalValues & {
  readonly requests: number;
  readonly failures: number;
  readonly status: number;
  readonly sensitive: boolean;
  readonly window: number;
};

export type ReviewLabel = Extract<Label, "normal" | "suspicious" | "uncertain">;

export interface ReviewModel {
  /** Set to true for any network client, including loopback. */
  readonly remoteRequired?: boolean;
  analyze(signals: ReviewSignals, prompt: string, signal: AbortSignal): ReviewLabel | PromiseLike<ReviewLabel>;
}

export interface Stage {
  readonly layer: Exclude<Layer, "0">;
  readonly source: string;
  readonly model: ReviewModel;
  readonly destination?: "local" | "remote";
  readonly when?: "always" | "flagged" | "uncertain";
  readonly prompt?: string;
}

export interface PipelineOptions {
  /** Attempts per event and simultaneous calls across runs. Default 4. */
  maxCalls?: number;
  /** Seconds per attempt. Default 2. */
  timeout?: number;
  strategy?: "cascade" | "parallel";
}

export interface ReviewOptions {
  schema?: SignalSchema;
  values?: SignalValues;
  /** Policy window in seconds. Default 60. */
  window?: number;
}

export class Statistics implements ReviewModel {
  constructor(mean?: number, sd?: number);
  readonly mean: number;
  readonly sd: number;
  analyze(signals: { readonly requests: number }, prompt?: string, signal?: AbortSignal): "normal" | "suspicious";
}

export class Pipeline {
  #private;
  constructor(stages: readonly Stage[], options?: PipelineOptions);
  readonly stages: readonly Required<Stage>[];
  readonly maxCalls: number;
  readonly timeout: number;
  readonly strategy: "cascade" | "parallel";
  run(event: ReviewEvent, options?: ReviewOptions): Promise<readonly Finding[]>;
}

export interface ReviewInboxOptions {
  maxPending?: number;
  flaggedOnly?: boolean;
}

export class ReviewInbox {
  #private;
  constructor(options?: ReviewInboxOptions);
  readonly maxPending: number;
  readonly flaggedOnly: boolean;
  readonly pending: number;
  readonly dropped: number;
  submit(event: ReviewEvent, values?: SignalValues, schema?: SignalSchema, window?: number): boolean;
  drain(pipeline: Pipeline, options?: { limit?: number }): Promise<readonly (readonly Finding[])[]>;
}
