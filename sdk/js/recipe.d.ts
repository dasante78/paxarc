import type { Pipeline, Stage } from "./pipeline.js";

/** Trusted application settings. Each source binds one model to one layer. */
export type Reviewer = Pick<Stage, "layer" | "model" | "destination" | "prompt">;

/** Bind decoded JSON to explicitly allowed reviewers without invoking them. */
export function loadRecipe(data: unknown, registry: Readonly<Record<string, Reviewer>>): Pipeline;
