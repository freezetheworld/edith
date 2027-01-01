import assert from "node:assert/strict";
import { test } from "node:test";
import { beginLoad, frameArrived, type MissionParts, snapshotArrived } from "../src/lib/mission-live.ts";

const snap = (seq: number, agents: { agent: string; tokens: number }[]) =>
  ({ seq, detail: null, board: null, waiting: null, team: null, notes: null, agents: { agents, handoffs: [] } }) as unknown as MissionParts & { seq: number };

test("frames that arrive while the snapshot loads are replayed on it, and unchanged rows keep their identity", () => {
  // The page asks for the snapshot; a frame (seq 6) arrives before the snapshot (seq 5) answers.
  let live = beginLoad(undefined);
  live = frameArrived(live, { seq: 6, parts: { agents: { lists: { agents: { upsert: [{ agent: "forge", tokens: 20 }] } } } } })!;
  live = snapshotArrived(live, snap(5, [{ agent: "forge", tokens: 10 }, { agent: "grit", tokens: 1 }]));
  const agents = () => (live.agents as unknown as { agents: { agent: string; tokens: number }[] }).agents;
  assert.deepEqual(agents().map((a) => a.tokens), [20, 1], "the newer frame wins over the older snapshot");
  assert.equal(live.seq, 6);

  // A frame that changes only forge leaves grit as the same object (its memoised card does not re-render).
  const grit = agents()[1];
  live = frameArrived(live, { seq: 7, parts: { agents: { lists: { agents: { upsert: [{ agent: "forge", tokens: 30 }] } } } } })!;
  assert.equal(agents()[1], grit);

  // Old frames are ignored; a removal with a new order applies; a gap (seq 9 after 7) marks the mission stale.
  live = frameArrived(live, { seq: 7, parts: { agents: { replace: { agents: [], handoffs: [] } } } })!;
  assert.equal(agents().length, 2);
  live = frameArrived(live, { seq: 9, parts: { agents: { lists: { agents: { remove: ["forge"], order: ["grit"] } } } } })!;
  assert.deepEqual(agents().map((a) => a.agent), ["grit"]);
  assert.equal(live.stale, true);
});
