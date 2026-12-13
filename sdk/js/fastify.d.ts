import type { FastifyInstance, FastifyRequest } from "fastify";
import type { GuardOptions as SharedOptions, GuardEvent } from "./common.js";

export type { Mode, Reason, Action, GuardEvent } from "./common.js";
export type GuardOptions = SharedOptions<FastifyRequest>;

export interface FastifyGuard {
  readonly defense:GuardOptions["defense"];
  readonly live:GuardOptions["live"];
  close():void;
  readonly events: readonly GuardEvent[];
  reset(): void;
}

export function installFastify(app: FastifyInstance, options?: GuardOptions): FastifyGuard;
