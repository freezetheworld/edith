"use client";

// One SVG for every edge, tool dot and travelling ticket chip. Nodes are HTML above it (canvas.tsx), so text stays crisp
// at any zoom. Nothing here owns a clock: the canvas's single rAF loop passes `now`.
//
// Geometry: Claude sits on top, the crew in rows below (fan.ts). A lead edge leaves Claude's base and drops into the top
// of an agent's card, right above its orb. A handoff between two agents in the same row hangs under the row as a U;
// between rows it runs from the bottom of the upper card to the top of the lower one. Every end has a small port dot.

import type { Board, LayoutEdge, LayoutNode } from "./fan.ts";
import { LEAD_ID } from "./fan.ts";
import { orbPalette } from "@/components/orb";
import type { Pulse, TicketMove } from "./types.ts";

const PULSE_MS = 900;
const MOVE_MS = 1500;
const LEAD_COLOUR = "#3d7bff";

type Point = { x: number; y: number };
type Cubic = [Point, Point, Point, Point];

const pathOf = (c: Cubic) => `M ${c[0].x} ${c[0].y} C ${c[1].x} ${c[1].y}, ${c[2].x} ${c[2].y}, ${c[3].x} ${c[3].y}`;

function cubicAt(p: Cubic, t: number): Point {
  const u = 1 - t;
  return {
    x: u * u * u * p[0].x + 3 * u * u * t * p[1].x + 3 * u * t * t * p[2].x + t * t * t * p[3].x,
    y: u * u * u * p[0].y + 3 * u * u * t * p[1].y + 3 * u * t * t * p[2].y + t * t * t * p[3].y,
  };
}

const cx = (node: LayoutNode) => node.x + node.w / 2;

/** Claude's base → the top of the agent's card. Vertical tangents at both ends, so it reads as a hanging cable. */
function leadCurve(lead: LayoutNode, to: LayoutNode): Cubic {
  const p0 = { x: cx(lead), y: lead.y + lead.h };
  const p3 = { x: cx(to), y: to.y };
  const bend = Math.max(48, (p3.y - p0.y) * 0.55);
  return [p0, { x: p0.x, y: p0.y + bend }, { x: p3.x, y: p3.y - bend }, p3];
}

/** Agent → agent. Same row: a U under the row; the return direction hangs a little deeper so the two never sit on top
 *  of each other. Different rows: bottom of the upper card to the top of the lower one. */
function handoffCurve(from: LayoutNode, to: LayoutNode, count: number): Cubic {
  const sameRow = Math.abs(from.y - to.y) < from.h / 2;
  if (sameRow) {
    const back = cx(from) > cx(to);
    const shift = back ? -14 : 14;
    const a = { x: cx(from) + shift, y: from.y + from.h };
    const b = { x: cx(to) - shift, y: to.y + to.h };
    const depth = Math.min(88, 34 + Math.abs(b.x - a.x) * 0.08 + (count - 1) * 6 + (back ? 18 : 0));
    return [a, { x: a.x, y: a.y + depth * 1.33 }, { x: b.x, y: b.y + depth * 1.33 }, b];
  }
  const down = to.y > from.y;
  const a = { x: cx(from), y: down ? from.y + from.h : from.y };
  const b = { x: cx(to), y: down ? to.y : to.y + to.h };
  const bend = Math.max(40, Math.abs(b.y - a.y) * 0.5) * (down ? 1 : -1);
  return [a, { x: a.x, y: a.y + bend }, { x: b.x, y: b.y - bend }, b];
}

const TONE = {
  ok: "var(--success)",
  bad: "var(--destructive)",
  quiet: "var(--muted-foreground)",
} as const;

type Props = {
  board: Board;
  pulses: Pulse[];
  moves: TicketMove[];
  now: number;
  motion: boolean;
  /** Agents with an attempt running: their lead edge carries a flowing light. */
  glow: ReadonlySet<string>;
  /** Agents that worked on the open ticket; edges to anything else dim. */
  highlight?: ReadonlySet<string> | null;
  /** Handoff edges touching this ticket grow stronger, while its panel is open. */
  ticket?: string | null;
  /** A handoff label or a travelling chip: open that ticket. */
  onTicket?: (key: string) => void;
};

export function Edges({ board, pulses, moves, now, motion, glow, highlight, ticket, onTicket }: Props) {
  const byId = new Map(board.nodes.map((node) => [node.id, node]));
  const lead = byId.get(LEAD_ID);
  if (!lead) return null;
  const leadEdges = new Map<string, LayoutEdge>();
  for (const edge of board.edges) if (edge.kind === "lead") leadEdges.set(edge.to, edge);

  const dots: { id: string; x: number; y: number; ok: boolean; colour: string; fade: number }[] = [];
  if (motion) {
    const newest = new Map<string, Pulse[]>();
    for (const pulse of pulses) {
      if (now - pulse.at > PULSE_MS || pulse.at > now + 50) continue;
      const list = newest.get(pulse.agent);
      if (list) list.push(pulse);
      else newest.set(pulse.agent, [pulse]);
    }
    for (const [agent, list] of newest) {
      // At most four dots a second per node; the rest are already counted in its numbers.
      const recent = list.filter((p) => now - p.at <= 1000).sort((a, b) => b.at - a.at).slice(0, 4);
      const node = byId.get(agent);
      if (!leadEdges.has(agent) || !node) continue;
      const curve = leadCurve(lead, node);
      recent.forEach((pulse, i) => {
        const t = Math.max(0, Math.min(1, (now - pulse.at) / PULSE_MS));
        const eased = 1 - (1 - t) ** 2;
        const point = cubicAt(curve, eased);
        dots.push({ id: `${agent}-${pulse.at}-${i}`, x: point.x, y: point.y, ok: pulse.ok, colour: orbPalette(agent)[1], fade: t > 0.85 ? (1 - t) / 0.15 : 1 });
      });
    }
  }

  const chips: { id: string; x: number; y: number; label: string; tone: string }[] = [];
  if (motion) {
    for (const move of moves) {
      const age = now - move.at;
      if (age < 0 || age > MOVE_MS) continue;
      const t = age / MOVE_MS;
      const eased = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2;
      const tone = move.kind === "done" ? TONE.ok : move.kind === "failed" ? TONE.bad : "var(--brand)";
      if (move.from === LEAD_ID || move.to === LEAD_ID) {
        // A lead edge is always drawn Claude → agent; a chip coming home travels it backwards.
        const target = byId.get(move.from === LEAD_ID ? move.to : move.from);
        if (!target) continue;
        const at = cubicAt(leadCurve(lead, target), move.to === LEAD_ID ? 1 - eased : eased);
        chips.push({ id: move.id, x: at.x, y: at.y, label: move.ticketKey, tone });
      } else {
        const from = byId.get(move.from);
        const to = byId.get(move.to);
        if (!from || !to) continue;
        const at = cubicAt(handoffCurve(from, to, 1), eased);
        chips.push({ id: move.id, x: at.x, y: at.y, label: move.ticketKey, tone });
      }
    }
  }

  const leadList = board.edges.filter((edge) => edge.kind === "lead");
  // A ticket that went A → B and back B → A is one conversation: draw one arc with an arrow at each end and one label,
  // not two loops with two stacked labels.
  const handoffs = board.edges.filter((edge) => edge.kind === "handoff");
  const byPair = new Map(handoffs.map((edge) => [`${edge.from}\u0000${edge.to}`, edge]));
  const handoffList = handoffs
    .filter((edge) => !(byPair.has(`${edge.to}\u0000${edge.from}`) && edge.from > edge.to))
    .map((edge) => {
      const back = byPair.get(`${edge.to}\u0000${edge.from}`);
      return { ...edge, both: Boolean(back), count: edge.count + (back?.count ?? 0), ticketKey: edge.ticketKey ?? back?.ticketKey };
    });

  return (
    <svg aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-visible" height={board.height} width={board.width}>
      <defs>
        <filter height="300%" id="edge-glow" width="300%" x="-100%" y="-100%">
          <feGaussianBlur stdDeviation="3.5" />
        </filter>
        <marker id="handoff-arrow" markerHeight="8" markerUnits="userSpaceOnUse" markerWidth="8" orient="auto-start-reverse" refX="6" refY="4" viewBox="0 0 8 8">
          <path d="M 0 0.5 L 7 4 L 0 7.5 z" fill="var(--muted-foreground)" fillOpacity={0.7} />
        </marker>
        <marker id="handoff-arrow-strong" markerHeight="8" markerUnits="userSpaceOnUse" markerWidth="8" orient="auto-start-reverse" refX="6" refY="4" viewBox="0 0 8 8">
          <path d="M 0 0.5 L 7 4 L 0 7.5 z" fill="var(--brand)" />
        </marker>
        {leadList.map((edge) => {
          const to = byId.get(edge.to);
          if (!to) return null;
          const curve = leadCurve(lead, to);
          return (
            <linearGradient gradientUnits="userSpaceOnUse" id={`lead-grad-${edge.to}`} key={edge.id} x1={curve[0].x} x2={curve[3].x} y1={curve[0].y} y2={curve[3].y}>
              <stop offset="0" stopColor={LEAD_COLOUR} />
              <stop offset="1" stopColor={orbPalette(edge.to)[0]} />
            </linearGradient>
          );
        })}
      </defs>

      {handoffList.map((edge) => {
        const from = byId.get(edge.from);
        const to = byId.get(edge.to);
        if (!from || !to) return null;
        const strong = Boolean(ticket && edge.ticketKey === ticket);
        const dim = Boolean(highlight && !(highlight.has(edge.from) && highlight.has(edge.to)));
        const curve = handoffCurve(from, to, edge.count);
        const mid = cubicAt(curve, 0.5);
        const label = edge.ticketKey ? `${edge.ticketKey}${edge.count > 1 ? ` · ${edge.count} moves` : ""}` : "";
        const width = label.length * 5.9 + 14;
        return (
          <g key={edge.id} opacity={dim ? 0.2 : 1} style={{ transition: "opacity 300ms" }}>
            <path
              d={pathOf(curve)}
              fill="none"
              markerEnd={strong ? "url(#handoff-arrow-strong)" : "url(#handoff-arrow)"}
              markerStart={edge.both ? (strong ? "url(#handoff-arrow-strong)" : "url(#handoff-arrow)") : undefined}
              stroke={strong ? "var(--brand)" : "var(--muted-foreground)"}
              strokeDasharray="2 5"
              strokeLinecap="round"
              strokeOpacity={strong ? 0.95 : 0.45}
              strokeWidth={strong ? 1.8 : 1.3}
            />
            {label && (
              <g
                onClick={onTicket ? () => onTicket(edge.ticketKey!) : undefined}
                onPointerDown={(event) => event.stopPropagation()}
                style={onTicket ? { cursor: "pointer", pointerEvents: "auto" } : undefined}
                transform={`translate(${mid.x - width / 2} ${mid.y - 9})`}
              >
                <rect fill="var(--background)" height={18} rx={9} stroke={strong ? "var(--brand)" : "var(--border-strong)"} strokeWidth={1} width={width} />
                <text fill={strong ? "var(--brand)" : TONE.quiet} fontFamily="var(--font-geist-mono), monospace" fontSize={9.5} fontWeight={500} textAnchor="middle" x={width / 2} y={12.4}>
                  {label}
                </text>
              </g>
            )}
          </g>
        );
      })}

      {leadList.map((edge) => {
        const to = byId.get(edge.to);
        if (!to) return null;
        const curve = leadCurve(lead, to);
        const d = pathOf(curve);
        const live = glow.has(to.id);
        const dim = Boolean(highlight && !highlight.has(to.id));
        const colour = orbPalette(edge.to);
        return (
          <g key={edge.id} opacity={dim ? 0.18 : 1} style={{ transition: "opacity 300ms" }}>
            {live && <path d={d} fill="none" filter="url(#edge-glow)" stroke={`url(#lead-grad-${edge.to})`} strokeOpacity={0.55} strokeWidth={5} />}
            <path
              className="orchestra-draw"
              d={d}
              fill="none"
              pathLength={1}
              stroke={`url(#lead-grad-${edge.to})`}
              strokeLinecap="round"
              strokeOpacity={live ? 0.95 : 0.4}
              strokeWidth={live ? 1.8 : 1.3}
              style={{ transition: "stroke-opacity 400ms, stroke-width 400ms" }}
            />
            {live && motion && (
              <path className="edge-flow" d={d} fill="none" stroke={colour[2]} strokeDasharray="3 25" strokeLinecap="round" strokeOpacity={0.9} strokeWidth={2.2} />
            )}
            <circle cx={curve[3].x} cy={curve[3].y} fill="var(--background)" r={3.6} stroke={colour[0]} strokeOpacity={live ? 1 : 0.6} strokeWidth={1.5} />
          </g>
        );
      })}

      {leadList.length > 0 && <circle cx={cx(lead)} cy={lead.y + lead.h} fill="var(--background)" r={4.2} stroke={LEAD_COLOUR} strokeWidth={1.6} />}

      {dots.map((dot) => (
        <g key={dot.id} opacity={dot.fade}>
          <circle cx={dot.x} cy={dot.y} fill={dot.ok ? dot.colour : "var(--destructive)"} filter="url(#edge-glow)" opacity={0.8} r={6} />
          <circle cx={dot.x} cy={dot.y} fill={dot.ok ? "#ffffff" : "var(--destructive)"} r={2.6} />
        </g>
      ))}

      {chips.map((chip) => {
        const width = chip.label.length * 6.2 + 16;
        return (
          <g
            key={chip.id}
            onClick={onTicket ? () => onTicket(chip.label) : undefined}
            onPointerDown={(event) => event.stopPropagation()}
            style={onTicket ? { cursor: "pointer", pointerEvents: "auto" } : undefined}
            transform={`translate(${chip.x - width / 2} ${chip.y - 10})`}
          >
            <rect fill={chip.tone} filter="url(#edge-glow)" height={20} opacity={0.45} rx={10} width={width} />
            <rect fill="var(--background)" height={20} rx={10} stroke={chip.tone} strokeWidth={1.4} width={width} />
            <text fill={chip.tone} fontFamily="var(--font-geist-mono), monospace" fontSize={10} fontWeight={600} textAnchor="middle" x={width / 2} y={13.6}>
              {chip.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
