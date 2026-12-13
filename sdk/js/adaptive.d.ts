import type { Finding } from "./contracts.js";
import type { Action, Reason } from "./common.js";

/** Return stable application facts from trusted code, never client-supplied identifiers. */
export interface Scope { tenant: string; actor: string; operation: string }
export interface DefenseOptions {
  mode?: "observe" | "approval" | "auto";
  threshold?: number;
  /** Number of seconds in a scoped activity window. */
  window?: number;
  /** Restriction lifetime in seconds. */
  ttl?: number;
  /** Event retention in seconds. */
  retention?: number;
  /** Wall clock seconds. For deterministic local tests. */
  clock?: () => number;
}
export interface VersionCheck { expectedVersion?: number }
export interface Restriction {
  id: number;
  scope: string;
  operation: string;
  start: number;
  reason: "volume"|"baseline"|"review";
  state: "observed"|"pending"|"active"|"rejected"|"rolled_back"|"expired";
  count: number;
  baseline: number|null;
  eventId: number;
  created: number;
  expires: number;
  version: number;
}
export interface Preview extends Restriction {
  events: number;
  wouldBlock: number;
  successful: number;
  ttl: number;
  currentVersion: number;
  cap:number|null;
  outcomes:{observed:number;served:number;stopped:number};
}
export interface Limit {
  operation: string;
  scope: string;
  cap: number|null;
  version: number;
}
export interface AuditEntry extends Limit {
  id: number;
  timestamp: number;
  action: string;
  previousCap: number|null;
  incidentId: number|null;
}
export interface Outcome {
  id: number;
  timestamp: number;
  operation: string;
  scope: string;
  status: number;
  requests: number;
  failures: number;
  start: number;
  window: number;
  reason: Reason;
  action: Action;
  retry: number;
  version: number;
}
export interface DefenseStatus extends Required<Omit<DefenseOptions,"clock">> {
  version: number;
  incidents: number;
  pending: number;
  active: number;
  events: number;
}
export class Defense {
  #private;
  constructor(path:string, options?: DefenseOptions);
  close(): void;
  status(): DefenseStatus;
  incidents(limit?:number): Restriction[];
  events(limit?:number): Outcome[];
  history(limit?:number): AuditEntry[];
  recommend(eventId:number, findings:readonly Finding[]): Restriction|null;
  preview(id:number, options?:{cap?:number}): Preview;
  storage(maxMb?:number):{bytes:number;maxMb:number;schema:number};
  undoLimit(historyId:number, options:{expectedVersion:number}):{restored:number|null;version:number;operation:string};
  approve(id:number, options?:VersionCheck & {cap?:number}): Restriction;
  reject(id:number, options?:VersionCheck): Restriction;
  rollback(id:number, options?:VersionCheck): Restriction;
  setLimit(operation:string, limit:number|null, options?:VersionCheck & {tenant?:string;actor?:string}): Limit;
  rules(): Limit[];
}
