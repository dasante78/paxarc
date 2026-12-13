export type Usage = Partial<Record<"records" | "bytes" | "tokens" | "cost", number>>;
export type ActionLimits = Usage & { requests?: number; unique?: number };
export interface ActionPolicy {
  /** Rolling window in seconds. */
  window: number;
  actor?: ActionLimits;
  tenant?: ActionLimits;
  approval?: boolean;
}
export interface Action {
  tenant: string;
  actor: string;
  operation: string;
  group: string;
  resource?: string;
  destination?: string;
  delegate?: string;
}
export interface ActionDetails {
  /** Upper bounds for every configured usage metric in the group. */
  usage?: Usage;
  /** Stable identifiers for every affected resource when counting distinct resources. */
  resources?: readonly string[];
}
export type ActionDecision =
  | { allowed: true; status: 200; reason: "allowed"; receipt: string }
  | { allowed: false; status: 403; reason: "unauthorized" | "approval"; receipt: null }
  | { allowed: false; status: 429; reason: `${"actor" | "tenant"}_${keyof ActionLimits}`; receipt: null };
export class ActionGate {
  #private;
  constructor(path: string, policies: Record<string, ActionPolicy>, options?: {clock?: () => number});
  /** Snapshot of current reservations. Admission always requires reserve. */
  usage(action: Action): {actor: ActionLimits; tenant: ActionLimits};
  /** Issue only in trusted application code following independent confirmation. */
  approve(action: Action, options?: ActionDetails & {ttl?: number}): string;
  reserve(action: Action, options: ActionDetails & {authorized: boolean; ticket?: string}): ActionDecision;
  /** Reduce a reservation once using verified final totals. */
  settle(receipt: string, actual: Usage): boolean;
  close(): void;
}
