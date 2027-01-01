// Where the canvas puts things. Pure: no React, no DOM, no clock. Claude sits at the top centre and each crew member
// takes a fixed slot in the rows beneath it. A slot is handed out once, by the order agents first appeared, so adding an
// agent never moves the ones already there. Each row fills outward from the middle: first under Claude, then right, left,
// right, left. Cards are vertical (orb on top), so edges run top-down from Claude's base to each agent's orb.

import type { Handoff } from "./types.ts";

export const LEAD_ID = "claude";
export const NODE_W = 216;
export const NODE_H = 212;
export const LEAD_W = 240;
export const LEAD_H = 236;
export const GAP_X = 40; // between cards in a row
export const GAP_Y = 120; // from Claude's base to the first row: room for the edges to curve
export const ROW_GAP = 96; // between rows: room for the handoff arcs that hang under a row
export const PAD = 56;
export const SLOTS_PER_ROW = 5;

/** Column offset for a place in a row: 0, +1, -1, +2, -2. */
const OUTWARD = [0, 1, -1, 2, -2] as const;

export type LayoutNode = {
  id: string;
  kind: "lead" | "agent";
  x: number;
  y: number;
  w: number;
  h: number;
};

export type LayoutEdge = {
  id: string;
  from: string;
  to: string;
  kind: "lead" | "handoff";
  dashed: boolean;
  /** The ticket on a handoff edge; a lead edge has none. */
  ticketKey?: string;
  /** How many moves this pair has seen (1 for a lead edge). */
  count: number;
};

export type Board = { nodes: LayoutNode[]; edges: LayoutEdge[]; width: number; height: number };

export type LayoutAgent = { id: string; firstAt: string };

/** Stable slot order: first appearance, then the name so two identical timestamps never swap places. */
export function slotOrder<T extends LayoutAgent>(agents: readonly T[]): T[] {
  return [...agents]
    .filter((agent) => agent.id !== LEAD_ID)
    .sort((a, b) => (a.firstAt === b.firstAt ? a.id.localeCompare(b.id) : a.firstAt.localeCompare(b.firstAt)));
}

/** The centre of an agent's slot, before the board is shifted into positive coordinates. Claude's centre is (0, 0). */
export function slotCentre(index: number): { x: number; y: number } {
  const row = Math.floor(index / SLOTS_PER_ROW);
  const column = OUTWARD[index % SLOTS_PER_ROW]!;
  return {
    x: column * (NODE_W + GAP_X),
    y: LEAD_H / 2 + GAP_Y + NODE_H / 2 + row * (NODE_H + ROW_GAP),
  };
}

export function layout(agents: readonly LayoutAgent[], handoffs: readonly Handoff[]): Board {
  const ordered = slotOrder(agents);
  const boxes: LayoutNode[] = [];

  boxes.push({ id: LEAD_ID, kind: "lead", x: -LEAD_W / 2, y: -LEAD_H / 2, w: LEAD_W, h: LEAD_H });
  ordered.forEach((agent, index) => {
    const centre = slotCentre(index);
    boxes.push({ id: agent.id, kind: "agent", x: centre.x - NODE_W / 2, y: centre.y - NODE_H / 2, w: NODE_W, h: NODE_H });
  });

  const minX = Math.min(...boxes.map((node) => node.x));
  const minY = Math.min(...boxes.map((node) => node.y));
  const maxX = Math.max(...boxes.map((node) => node.x + node.w));
  const maxY = Math.max(...boxes.map((node) => node.y + node.h));
  const nodes = boxes.map((node) => ({ ...node, x: node.x - minX + PAD, y: node.y - minY + PAD }));

  const edges: LayoutEdge[] = ordered.map((agent) => ({
    id: `lead:${agent.id}`,
    from: LEAD_ID,
    to: agent.id,
    kind: "lead",
    dashed: false,
    count: 1,
  }));

  // One handoff edge per ordered pair. Back-and-forth between the same two agents stays two edges (one per direction),
  // each with its own bow; repeated moves on a direction add to that edge's count.
  const known = new Set(ordered.map((agent) => agent.id));
  const byPair = new Map<string, LayoutEdge>();
  for (const handoff of handoffs) {
    if (!known.has(handoff.from) || !known.has(handoff.to) || handoff.from === handoff.to) continue;
    const key = `${handoff.from}\u0000${handoff.to}`;
    const have = byPair.get(key);
    if (have) {
      have.count += Math.max(1, handoff.count);
      if (handoff.ticketKey) have.ticketKey = handoff.ticketKey;
    } else {
      byPair.set(key, {
        id: `handoff:${handoff.from}:${handoff.to}`,
        from: handoff.from,
        to: handoff.to,
        kind: "handoff",
        dashed: true,
        ticketKey: handoff.ticketKey || undefined,
        count: Math.max(1, handoff.count),
      });
    }
  }
  edges.push(...byPair.values());

  return { nodes, edges, width: maxX - minX + PAD * 2, height: maxY - minY + PAD * 2 };
}
