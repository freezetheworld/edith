import assert from "node:assert/strict";
import { test } from "node:test";
import { LEAD_ID, layout } from "../src/app/(app)/claude/viewport/fan.ts";

// The canvas puts Claude at the top centre and gives each agent a slot in the rows beneath by first appearance (§15.2).
// Slot order is what must never change; the board itself may be re-centred when a new row opens.

const at = (i: number) => new Date(Date.UTC(2026, 0, 1, 0, 0, i)).toISOString();
const agents = (...ids: string[]) => ids.map((id, i) => ({ id, firstAt: at(i) }));
const relative = (nodes: ReturnType<typeof layout>["nodes"]) => {
  const lead = nodes.find((node) => node.id === LEAD_ID)!;
  return new Map(nodes.filter((node) => node.id !== LEAD_ID).map((node) => [node.id, { x: node.x - lead.x, y: node.y - lead.y }]));
};

test("an agent keeps its slot when another agent is added", () => {
  const before = layout(agents("forge", "grit", "scout", "muse", "pilot"), []);
  const after = layout(agents("forge", "grit", "scout", "muse", "pilot", "nova"), []);
  const was = relative(before.nodes);
  const now = relative(after.nodes);
  for (const [id, slot] of was) {
    const moved = now.get(id)!;
    assert.ok(Math.abs(moved.x - slot.x) < 1e-9 && Math.abs(moved.y - slot.y) < 1e-9, `${id} moved when nova was added`);
  }
  // The sixth agent opens the second row, below the first.
  const sixth = after.nodes.find((node) => node.id === "nova")!;
  const forge = after.nodes.find((node) => node.id === "forge")!;
  assert.ok(sixth.y >= forge.y + forge.h);
});

test("no two nodes overlap at twelve agents", () => {
  const board = layout(agents("forge", "grit", "scout", "muse", "pilot", "nova", "worker", "lumen", "atlas", "echo", "sage", "vista"), []);
  assert.equal(board.nodes.length, 13); // Claude plus twelve agents
  for (let i = 0; i < board.nodes.length; i += 1) {
    for (let j = i + 1; j < board.nodes.length; j += 1) {
      const a = board.nodes[i]!;
      const b = board.nodes[j]!;
      const apart = a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;
      assert.ok(apart, `${a.id} overlaps ${b.id}`);
    }
  }
});

test("handoff edges are one per pair, with their counts added up", () => {
  const board = layout(agents("forge", "grit"), [
    { from: "forge", to: "grit", ticketKey: "SAN-11", count: 1 },
    { from: "forge", to: "grit", ticketKey: "SAN-12", count: 2 },
    { from: "grit", to: "forge", ticketKey: "SAN-12", count: 1 },
    { from: "forge", to: "missing", ticketKey: "SAN-14", count: 1 },
  ]);
  const handoffs = board.edges.filter((edge) => edge.kind === "handoff");
  assert.equal(handoffs.length, 2);
  const forward = handoffs.find((edge) => edge.from === "forge" && edge.to === "grit")!;
  assert.equal(forward.count, 3);
  assert.equal(forward.ticketKey, "SAN-12");
  assert.equal(handoffs.find((edge) => edge.from === "grit" && edge.to === "forge")!.count, 1);
  assert.equal(board.edges.filter((edge) => edge.kind === "lead").length, 2);
});
