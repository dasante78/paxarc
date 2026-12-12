import type { Request, RequestHandler } from "express";
import type { GuardOptions as SharedOptions, GuardEvent } from "./common.js";

export type { Mode, Reason, Action, GuardEvent } from "./common.js";
export type GuardOptions<TRequest = Request> = SharedOptions<TRequest>;

export interface Guard {
  readonly middleware: RequestHandler;
  readonly events: readonly GuardEvent[];
  reset(): void;
}

export function createGuard(options?: GuardOptions): Guard;
