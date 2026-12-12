import type { FastifyInstance, FastifyRequest } from "fastify";
import type { GuardOptions as SharedOptions, GuardEvent } from "./common.js";

export type { Mode, Reason, Action, GuardEvent } from "./common.js";
export type GuardOptions = SharedOptions<FastifyRequest>;

export interface FastifyGuard {
  readonly events: readonly GuardEvent[];
  reset(): void;
}

export function installFastify(app: FastifyInstance, options?: GuardOptions): FastifyGuard;
