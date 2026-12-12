export type Destination = "local" | "log" | "remote";
export type SignalValues = Readonly<Record<string, boolean | number | string>>;
export interface SignalDefinition {
  readonly name: string;
  readonly kind: "bool" | "int" | "float" | "str";
  readonly destinations?: readonly Destination[];
}

export class SignalSchema {
  #private;
  constructor(fields?: readonly SignalDefinition[]);
  readonly fields: readonly Required<SignalDefinition>[];
  validate(values: unknown): SignalValues;
  project(values: unknown, destination: Destination): SignalValues;
  toJSON(): Required<SignalDefinition>[];
}

export type Layer = "0" | "1" | "1.5" | "2" | "3" | "4";
export type Label = "normal" | "suspicious" | "uncertain" | "unavailable" | "skipped";
export type Recommendation = "none" | "review" | "notify";

export interface Finding {
  readonly schema_version: "1.0";
  readonly layer: Layer;
  readonly source: string;
  readonly label: Label;
  readonly evidence: readonly string[];
  readonly score: number | null;
  readonly recommendation: Recommendation;
}

export type FindingInput = Pick<Finding, "layer" | "source" | "label"> & Partial<Finding>;
export function finding(input: FindingInput): Finding;
export function parseFinding(input: unknown): Finding;
export function summarize(findings: Iterable<FindingInput>): Exclude<Label, "skipped">;
