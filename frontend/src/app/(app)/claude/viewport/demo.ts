// DEV ONLY. A fake mission for building and looking at the canvas before Phase 6 wires the real slice. It is shown only
// when the URL has ?demo=1 (claude-view.tsx). Delete this file when the live feed replaces it; nothing else imports it.

import type { AgentNodeData, Handoff, Pulse, RunningAttempt, TicketMove, ViewportData } from "./types.ts";

const SCHEDULE = [
  { id: "arkhic", emoji: "", role: "the Builder: writes the code in small, tested steps", at: 1 },
  { id: "kritarch", emoji: "", role: "the Reviewer: reads the diff against the ticket", at: 3 },
  { id: "argonaut", emoji: "", role: "the Researcher: finds what is true before we build", at: 7 },
  { id: "morphe", emoji: "", role: "the Designer: layout, spacing and wording", at: 12 },
  { id: "kybernet", emoji: "", role: "the Operator: runs commands and reads the output", at: 18 },
] as const;

const TOOLS: Record<string, string[]> = {
  arkhic: ["code_patch backend/app/reports/csv.py", "code_read backend/app/reports/views.py", "code_run pytest -q", "code_patch backend/app/reports/export.py"],
  kritarch: ["code_read backend/app/reports/csv.py", "code_run uv run pytest tests/reports -q", "ticket_note approved the column order"],
  argonaut: ["web_search csv streaming python", "vault_read reports-notes"],
  morphe: ["code_patch frontend/src/app/reports/page.tsx"],
  kybernet: ["terminal_run npm test"],
};

const SCRIPTED_MOVES: Record<number, { ticketKey: string; from: string; to: string; kind: TicketMove["kind"] }> = {
  2: { ticketKey: "SAN-11", from: "claude", to: "arkhic", kind: "start" },
  5: { ticketKey: "SAN-11", from: "arkhic", to: "kritarch", kind: "review" },
  9: { ticketKey: "SAN-11", from: "kritarch", to: "claude", kind: "done" },
  12: { ticketKey: "SAN-12", from: "claude", to: "arkhic", kind: "start" },
  16: { ticketKey: "SAN-12", from: "arkhic", to: "kritarch", kind: "review" },
  19: { ticketKey: "SAN-12", from: "kritarch", to: "arkhic", kind: "review" },
};

export type Demo = { step: number; agents: AgentNodeData[]; pulses: Pulse[]; moves: TicketMove[]; history: TicketMove[] };

function attempt(ticketKey: string, role: string, age: number, length: number): RunningAttempt {
  const share = Math.min(1, (age + 1) / length);
  const work = Math.round(50 * share);
  const verified = role === "review" ? Math.round(35 * Math.min(1, (age + 1) / Math.max(2, length - 1))) : Math.round(35 * share);
  const reviewed = role === "review" && share >= 0.8 ? 15 : 0;
  return {
    taskId: ticketKey === "SAN-11" ? 11 : 12,
    ticketKey,
    role,
    progress: { work, verified, reviewed, total: Math.min(100, work + verified + reviewed) },
    lastTool: (TOOLS[role === "review" ? "kritarch" : "arkhic"] ?? TOOLS.arkhic!)[age % 4]!,
  };
}

function runningFor(agent: string, step: number): RunningAttempt[] {
  if (agent === "arkhic") {
    if (step >= 2 && step < 9) return [attempt("SAN-11", "build", step - 2, 6)];
    if (step >= 12 && step < 19) return [attempt("SAN-12", "build", step - 12, 6)];
  }
  if (agent === "kritarch") {
    if (step >= 5 && step < 9) return [attempt("SAN-11", "review", step - 5, 4)];
    if (step >= 16 && step < 21) return [attempt("SAN-12", "review", step - 16, 5)];
  }
  return [];
}

function ticketsFor(agent: string, step: number, running: number): AgentNodeData["tickets"] {
  if (agent === "arkhic") {
    return { total: step >= 12 ? 2 : step >= 2 ? 1 : 0, done: step >= 9 ? 1 : 0, active: running, failed: step >= 22 ? 1 : 0 };
  }
  if (agent === "kritarch") return { total: step >= 16 ? 2 : step >= 5 ? 1 : 0, done: step >= 9 ? 1 : 0, active: running, failed: 0 };
  if (agent === "argonaut") return { total: step >= 7 ? 1 : 0, done: step >= 11 ? 1 : 0, active: 0, failed: 0 };
  return { total: step >= 12 ? 1 : 0, done: 0, active: 0, failed: 0 };
}

function handoffsOf(history: TicketMove[]): Handoff[] {
  const known = new Set<string>(SCHEDULE.map((agent) => agent.id));
  const byPair = new Map<string, Handoff>();
  for (const move of history) {
    if (!known.has(move.from) || !known.has(move.to) || move.from === move.to) continue;
    const key = `${move.from}\0${move.to}`;
    const have = byPair.get(key);
    if (have) {
      have.count += 1;
      have.ticketKey = move.ticketKey;
    } else byPair.set(key, { from: move.from, to: move.to, ticketKey: move.ticketKey, count: 1 });
  }
  return [...byPair.values()];
}

export function createDemo(): Demo {
  return { step: 0, agents: [], pulses: [], moves: [], history: [] };
}

/** One tick of the fake mission; claude-view calls this on a timer while ?demo=1 is in the address. */
export function advanceDemo(demo: Demo, now = Date.now()): Demo {
  const step = demo.step + 1;
  const agents = SCHEDULE.filter((agent) => step >= agent.at).map<AgentNodeData>((config) => {
    const running = runningFor(config.id, step);
    const tickets = ticketsFor(config.id, step, running.length);
    const age = step - config.at + 1;
    const prompt = config.id === "argonaut" ? 22_000 * Math.min(age, 3) : 41_000 * Math.min(age, 12);
    const completion = Math.round(prompt * 0.06);
    return {
      id: config.id,
      agent: config.id,
      emoji: config.emoji,
      label: config.id.charAt(0).toUpperCase() + config.id.slice(1),
      role: config.role,
      firstAt: new Date(now - (step - config.at) * 1100).toISOString(),
      running,
      tickets,
      tokens: { prompt, cached: Math.round(prompt * 0.4), completion },
      costUsd: Math.round(((prompt + completion) / 1_000_000) * 0.9 * 10_000) / 10_000,
      lastTool: (TOOLS[config.id] ?? [])[step % (TOOLS[config.id]?.length ?? 1)] ?? "",
      stalled: config.id === "kybernet" && step > 20 && step % 9 < 3,
      needsYou: config.id === "arkhic" && step >= 22,
      models: ["claude-sonnet-4-5 · Anthropic"],
      successRate: tickets.done + tickets.failed > 0 ? tickets.done / (tickets.done + tickets.failed) : null,
    };
  });

  const pulses = [...demo.pulses];
  for (const agent of agents) {
    if (agent.running.length === 0) continue;
    pulses.push({ agent: agent.id, tool: agent.running[0]!.lastTool, ok: step % 7 !== 0, at: now });
  }
  if (step % 3 === 0) {
    const arkhic = agents.find((agent) => agent.id === "arkhic");
    if (arkhic?.running.length) pulses.push({ agent: "arkhic", tool: arkhic.running[0]!.lastTool, ok: true, at: now + 20 });
  }

  const moves = [...demo.moves];
  const scripted = SCRIPTED_MOVES[step];
  const history = [...demo.history];
  if (scripted) {
    const move: TicketMove = { ...scripted, id: `${scripted.ticketKey}-${step}`, at: now };
    moves.push(move);
    history.push(move);
  }

  return {
    step,
    agents,
    pulses: pulses.filter((pulse) => now - pulse.at < 5000).slice(-30),
    moves: moves.filter((move) => now - move.at < 5000).slice(-12),
    history,
  };
}

export function demoViewport(demo: Demo): ViewportData {
  return { lead: leadOf(demo), agents: demo.agents, handoffs: handoffsOf(demo.history), pulses: demo.pulses, moves: demo.moves };
}

function leadOf(demo: Demo): ViewportData["lead"] {
  const active = demo.agents.reduce((sum, agent) => sum + agent.running.length, 0);
  const cost = demo.agents.reduce((sum, agent) => sum + (agent.costUsd ?? 0), 0);
  return {
    sessionId: 0,
    title: "Add CSV export to reports",
    status: active > 0 ? "working" : "planning",
    running: true,
    agents: demo.agents.length,
    ticketsDone: demo.step >= 9 ? 1 : 0,
    ticketsTotal: 2,
    costUsd: Math.round((1.0834 + cost) * 100) / 100,
    pending: demo.step >= 16 ? 1 : 0,
  };
}
