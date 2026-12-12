export type Mode = "monitor" | "alert" | "protect";
export type Reason = "normal" | "auth_failure" | "ownership" | "auth_limit" | "rate_limit" | "reset";
export type Action = "allow" | "flag" | "would_block" | "block" | "reset";

export interface GuardEvent {
  readonly schema_version: "1.0";
  readonly timestamp: number;
  readonly actor: string;
  readonly route: string;
  readonly status: number;
  readonly requests: number;
  readonly failures: number;
  readonly reason: Reason;
  readonly action: Action;
  readonly retry: number;
  readonly signals: Readonly<Record<string, never>>;
}

export interface GuardOptions<TRequest> {
  mode?: Mode;
  limit?: number;
  failures?: number;
  /** Fixed window in seconds. */
  window?: number;
  capacity?: number;
  sensitive?: readonly string[];
  principal?: (request: TRequest) => string | number | bigint | null | undefined;
  denied?: (request: TRequest) => boolean;
  /** Monotonic seconds, primarily for deterministic tests. */
  clock?: () => number;
  sink?: (event: GuardEvent) => void;
  logger?: {
    warn(message: string, event: GuardEvent): void;
    error(message: string): void;
  };
}
