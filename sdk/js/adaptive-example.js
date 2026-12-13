// Run with npm run adaptive in sdk/js. All traffic and identities are synthetic.
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import Fastify from "fastify";
import { Defense } from "@paxarc/basic/adaptive";
import { installFastify } from "@paxarc/basic/fastify";
import { ScoredModel } from "@paxarc/basic/models";
import { Pipeline } from "@paxarc/basic/pipeline";
import { SignalSchema } from "@paxarc/basic/contracts";

const directory = mkdtempSync(join(tmpdir(), "paxarc-demo-"));
const defense = new Defense(join(directory, "node.sqlite"));
const app = Fastify();
try {
  const queue = [];
  // Simulate an authenticated session in a sequential, in-memory test.
  // In an app, get the identity from verified request-local state.
  let actor = "alice";
  installFastify(app, {
    mode: "protect", defense, principal: () => actor,
    scope: () => ({ tenant: "demo", actor, operation: "export" }),
    onDefenseEvent(id, event) {
      if (queue.length < 16) queue.push({ id, event });
    },
    logger: { warn() {}, error: console.error },
  });
  app.get("/export", async () => ({ records: 40 }));
  const request = async () => (await app.inject("/export")).statusCode;
  assert.equal(await request(), 200);

  // This toy score demonstrates wiring only. Replace it with your own model.
  const schema = new SignalSchema([{ name: "records", kind: "int" }]);
  const model = new ScoredModel(({ records }) => records >= 40 ? 0.95 : 0.1);
  const pipeline = new Pipeline([{ layer: "1", source: "batch_size", model }]);
  const { id, event } = queue.shift();
  const findings = await pipeline.run(event, { schema, values: { records: 40 } });
  const proposal = defense.recommend(id, findings);
  assert.equal(proposal.state, "pending");
  const preview = defense.preview(proposal.id);
  console.log("Original response 200. Pending review affects", preview.wouldBlock, "prior request.");

  // Simulate separate operator actions. Keep these out of the model callback.
  defense.approve(proposal.id, { expectedVersion: preview.currentVersion });
  assert.equal(await request(), 429);
  actor = "bob";
  assert.equal(await request(), 200);
  defense.rollback(proposal.id, { expectedVersion: defense.status().version });
  actor = "alice";
  assert.equal(await request(), 200);
  console.log("After approval, Alice got 429 and Bob got 200. After rollback, Alice got 200.");
} finally {
  await app.close();
  defense.close();
  rmSync(directory, { recursive: true, force: true });
}
