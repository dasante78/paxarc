import type { Live, LiveDecision, LiveOptions, RemoteDefense } from "./live.js";
import type { Settings } from "./settings.js";
import type { Defense, DefenseOptions, Scope } from "./adaptive.js";
import type { SignalSchema, SignalValues } from "./contracts.js";

export type Mode = "monitor" | "alert" | "protect";
export type Reason = "normal" | "auth_failure" | "ownership" | "auth_limit" | "rate_limit" | "adaptive_block" | "operation_limit" | "tenant_limit" | "reset"
  | "live_shadow" | "live_block" | "live_throttle" | "live_flag" | "live_unavailable" | "coordinator_unavailable";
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
  readonly live?:LiveDecision;
  readonly signals: SignalValues;
}

export interface GuardOptions<TRequest> {
  mode?: Mode;
  settings?:Partial<Settings>;
  adaptive?:"observe"|"approve"|"approval"|"auto";
  adaptiveOptions?:Omit<DefenseOptions,"mode">;
  directory?:string;
  ai?:Settings["provider"]|"behavior";
  localOnly?:boolean;
  model?:string;
  maxTokens?:number;
  liveOptions?:Omit<LiveOptions<TRequest>,"localOnly">;
  live?:Live<TRequest> | Readonly<Record<string,Live<TRequest>>>;
  limit?: number;
  failures?: number;
  /** Fixed window in seconds. */
  window?: number;
  capacity?: number;
  sensitive?: readonly string[];
  principal?: (request: TRequest) => string | number | bigint | null | undefined;
  denied?: (request: TRequest) => boolean;
  /** Pass both options together. Null marks a deliberately unscoped request. */
  defense?: Defense | RemoteDefense;
  scope?: (request:TRequest) => Scope | null;
  onDefenseEvent?: (eventId:number, event:GuardEvent) => void;
  /** Pair with a synchronous provider of trusted application facts. */
  signalSchema?: SignalSchema;
  signalProvider?: (request: TRequest) => SignalValues;
  /** Trusted code only. Receives all validated fields for destination-specific projection. */
  inbox?: {
    submit(event: GuardEvent, values: SignalValues, schema: SignalSchema | undefined, window: number): void;
  };
  /** Monotonic seconds, primarily for deterministic tests. */
  clock?: () => number;
  sink?: (event: GuardEvent) => void;
  logger?: {
    warn(message: string, event: GuardEvent): void;
    error(message: string): void;
  };
}
