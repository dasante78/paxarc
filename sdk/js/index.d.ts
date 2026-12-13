import type { Request, RequestHandler } from "express";
import type { GuardOptions as SharedOptions, GuardEvent } from "./common.js";

export { Live, Behavior, RemoteDefense } from "./live.js";
export type { LiveOptions, LiveReviewer, LiveSignals, LiveDecision, LiveAction } from "./live.js";
export type { Mode, Reason, Action, GuardEvent } from "./common.js";
export type GuardOptions<TRequest = Request> = SharedOptions<TRequest>;

export interface Guard {
  readonly middleware: RequestHandler;
  readonly defense:GuardOptions["defense"];
  readonly live:GuardOptions["live"];
  close():void;
  readonly events: readonly GuardEvent[];
  reset(): void;
}

export function createGuard(options?: GuardOptions): Guard;

export function protect(options?:GuardOptions):RequestHandler & Omit<Guard,"middleware">;
