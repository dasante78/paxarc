import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const fixtures = JSON.parse(readFileSync(new URL("../../compat/cases.json", import.meta.url), "utf8"));
assert.equal(fixtures.version, 1);
export const { policy, cases } = fixtures;
assert.equal(cases.length, 27);
assert.equal(cases.flatMap(c => c.steps).reduce((n, s) => n + s.repeat, 0), 1851);

export function* expand(steps) {
  for (const { request, repeat, expect, increment } of steps) {
    for (let i = 0; i < repeat; i++) {
      yield {
        request,
        expect: {
          ...expect,
          requests: expect.requests + i * increment.requests,
          failures: expect.failures + i * increment.failures,
        },
      };
    }
  }
}
