// What the /claude canvas draws. Pure types: no React, no fetch. Phase 6/7 fill them from
// GET /orchestra/missions/{id}/agents (spec §15.3) through viewportFromAgents below, and from the existing orchestra
// live events; the demo feed uses the same shapes.

import type { MissionAgentsDto, Progress, TicketMove, Tokens, ToolPulse } from "@/lib/orchestra";

export type { MissionAgentsDto, Progress, TicketMove, Tokens } from "@/lib/orchestra";

export type RunningAttempt = {
  taskId: number;
  ticketKey: string;
  /** build | fix | review | research. */
  role: string;
  progress: Progress;
  /** The attempt's latest tool, already shortened for one line. */
  lastTool: string;
};

export type TicketCounts = { total: number; done: number; active: number; failed: number };

/** One crew member Claude used in this mission: one node, for the whole mission (§15.1). */
export type AgentNodeData = {
  /** The crew name, unique in a mission; handoffs name agents by this. */
  id: string;
  agent: string;
  emoji: string;
  /** "Arkhic": the name only (agents are drawn as orbs, never emojis). */
  label: string;
  role: string;
  /** ISO time of its first attempt: the fan slot follows this order and never changes. */
  firstAt: string;
  running: RunningAttempt[];
  tickets: TicketCounts;
  tokens: Tokens;
  /** null when a model used by this agent has no price: show "no price", never $0. */
  costUsd: number | null;
  /** Its latest tool even when nothing runs, e.g. the last step of a finished ticket. */
  lastTool?: string;
  stalled?: boolean;
  /** An approval or question waits on the owner. */
  needsYou?: boolean;
  models?: string[];
  successRate?: number | null;
};

/** Claude at the centre-left of the canvas. */
export type ClaudeLead = {
  sessionId: number;
  title?: string;
  /** planning | working | idle | waiting */
  status: string;
  /** A lead turn is running: the halo breathes and lead edges glow. */
  running: boolean;
  /** How many crew members the mission has: one node each. */
  agents: number;
  ticketsDone: number;
  ticketsTotal: number;
  /** Claude's own turns plus every EDITH attempt. */
  costUsd: number | null;
  /** Approvals, plan approvals and questions waiting on the owner. */
  pending?: number;
};

/** A ticket that moved from one agent to another; repeated moves between the same pair reuse one edge. */
export type Handoff = { from: string; to: string; ticketKey: string; count: number };

/** One tool call, for the node flash and the dot on its incoming edge. */
export type Pulse = ToolPulse;

/** Everything the canvas draws for one mission, already mapped from the wire shapes. */
export type ViewportData = {
  lead: ClaudeLead;
  agents: AgentNodeData[];
  handoffs: Handoff[];
  pulses: Pulse[];
  moves: TicketMove[];
};

// The wire shape of GET /orchestra/missions/{id}/agents comes from lib/orchestra (MissionAgentsDto).

/** Older backends prefixed labels with an emoji ("🔨 Forge"); strip it, the node draws the agent's orb instead. */
function bareLabel(label: string, emoji: string, agent: string): string {
  const trimmed = label.replace(emoji, "").trim();
  return trimmed || agent.charAt(0).toUpperCase() + agent.slice(1);
}

/** Turn the route's answer into canvas props. Pulses and moves come from the live slice, which the page already has. */
export function viewportFromAgents(
  lead: ClaudeLead,
  payload: MissionAgentsDto,
  pulses: Pulse[] = [],
  moves: TicketMove[] = [],
): ViewportData {
  const agents = (payload.agents ?? []).map<AgentNodeData>((row) => ({
    id: row.agent,
    agent: row.agent,
    emoji: "",
    label: bareLabel(row.label, row.emoji, row.agent),
    role: row.role,
    firstAt: row.first_at,
    running: (row.running ?? []).map((attempt) => ({
      taskId: attempt.task_id,
      ticketKey: attempt.ticket_key,
      role: attempt.role,
      progress: attempt.progress,
      lastTool: attempt.last_tool,
    })),
    tickets: row.tickets,
    tokens: row.tokens,
    costUsd: row.cost_usd,
    stalled: false,
    needsYou: false,
    models: row.models,
    successRate: row.success_rate,
  }));
  const handoffs = (payload.handoffs ?? []).map((row) => ({ from: row.from, to: row.to, ticketKey: row.ticket_key, count: row.count }));
  return { lead, agents, handoffs, pulses, moves };
}
