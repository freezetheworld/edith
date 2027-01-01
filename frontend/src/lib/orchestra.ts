// The orchestra from the page's side: the mission, its attempts and tickets, the board Claude reads, and the API calls.
// Types mirror backend/app/features/orchestra/events.py exactly; keep the names there in step with them.

import type { TerminalRun } from "./agent";
import type { LeadNote } from "./claude";
import { api, ApiRequestError } from "./api";

/** One mission as the list and the mission route return it. The list adds counts, tasks and cost. */
export type Mission = {
  id: number;
  session_id: number;
  title: string;
  origin: "page" | "terminal" | string;
  repo: string;
  base_ref: string;
  key_prefix: string;
  status: string;
  created_at: string;
  updated_at: string;
  counts?: Record<string, number>;
  tasks?: number;
  cost_usd?: number | null;
  /** Percent done (GET /missions lists it, so a list row needs no detail fetch). */
  progress?: number;
  /** Node kinds the owner added to this mission (GET /orchestra/nodes); a page mission starts empty. */
  nodes?: string[];
};

/** One mission node a plugin declares in its FEATURE.toml (`[[plugins.nodes]]`), from GET /orchestra/nodes. */
export type NodeKindDto = { kind: string; label: string; description: string; icon: string; singleton: boolean; source: string };

/** The lead Claude chat behind a mission, from GET /missions/{id}. */
export type MissionLead = {
  session_id: number;
  autonomy: string;
  running: boolean;
  turns: number;
  cost_usd: number;
  model: string;
  cwd: string;
};

export type Tokens = { prompt: number; cached: number; completion: number };

/** The three honest parts of a ticket's progress (§14.4). */
export type Progress = { work: number; verified: number; reviewed: number; total?: number };

export type TaskMetrics = {
  steps: number;
  tool_calls: Record<string, number>;
  tokens: Tokens;
  /** null when a model the attempt used has no price: show "no price", never $0. */
  cost_usd: number | null;
  models: string[];
  last_tool: string;
  last_tool_name: string;
  approvals_pending: number;
  max_steps: number;
  needs_you: boolean;
};

export type TaskCommand = { cmd: string; exit: number; ms?: number; tail?: string };

/** What an attempt did, from its result JSON (§6.2). Every field is optional until the attempt finishes. */
export type TaskResult = {
  status?: string;
  answer?: string;
  branch?: string;
  base_commit?: string;
  commit?: string;
  diff_stat?: string;
  files?: string[];
  outside_owns?: string[];
  commands?: TaskCommand[];
  acceptance_ran?: Record<string, boolean>;
  steps?: number;
  tool_calls?: Record<string, number>;
  tokens?: Tokens;
  cost_usd?: number | null;
  models?: string[];
  duration_s?: number;
  approvals_pending?: number;
  notes?: string[];
};

/** One attempt: a crew member on one task, in one role (§6). */
export type AgentTask = {
  id: number;
  mission_id: number;
  session_id: number | null;
  ticket_id: number | null;
  /** The team member this task went to (team mode); its chat is shared with the member's other tasks. */
  member_id?: number | null;
  role: string;
  agent: string;
  title: string;
  spec: Record<string, unknown>;
  status: string;
  review: string;
  stalled: boolean;
  depends_on: number[];
  isolation: string;
  worktree: string;
  branch: string;
  base_commit: string;
  result: TaskResult;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  metrics: TaskMetrics;
};

export type Criterion = { id?: string; text?: string; check?: string; run?: string; result?: { passed?: boolean; exit?: number; ms?: number; tail?: string } };

/** A ticket with its plan and computed progress, from events.ticket_out. */
export type Ticket = {
  id: number;
  mission_id: number;
  key: string;
  title: string;
  description: string;
  kind: string;
  size: string;
  priority: number;
  state: string;
  owns: string[];
  criteria: Criterion[];
  depends_on: number[];
  parent_id: number | null;
  branch: string;
  worktree: string;
  base_commit: string;
  review: Record<string, unknown>;
  created_by: string;
  points: number;
  progress: Progress & { plan: { done: number; total: number }; criteria: { passed: number; failed: number; total: number } };
  created_at: string;
  updated_at: string;
  started_at: string | null;
  done_at: string | null;
};

export type MissionProgress = {
  total: number;
  points_done: number;
  points_total: number;
  counts: Record<string, number>;
};

/** GET /missions/{id}: the mission, its lead, its attempts and its tickets, plus the computed progress. */
export type MissionDetail = Mission & {
  lead: MissionLead;
  tasks: AgentTask[];
  tickets: Ticket[];
  progress: MissionProgress;
};

/** One card on GET /missions/{id}/board. The ticket fields are optional: older builds return attempt cards only. */
export type BoardCard = {
  id: number;
  agent: string;
  title: string;
  status: string;
  stalled: boolean;
  review: string;
  last_tool: string;
  minutes: number;
  cost_usd: number | null;
  ticket_id?: number | null;
  ticket_key?: string;
  state?: string;
  progress?: Progress;
  attempts?: number;
  needs_you?: boolean;
};

/** A ticket chip moving between two agents, or between Claude and an agent (§15.1). */
export type TicketMove = {
  id: string;
  ticketKey: string;
  from: string;
  to: string;
  kind: "start" | "review" | "done" | "failed";
  at: number;
};

/** One tool call on the live bus, turned into a pulse on the canvas. */
export type ToolPulse = { agent: string; tool: string; ok: boolean; at: number };

// GET /missions/{id}/agents (§15.3). The route groups the existing attempt rows by crew member; it is built in Phase 7.
export type AgentRunningDto = { task_id: number; ticket_key: string; role: string; progress: Progress; last_tool: string };

export type AgentDto = {
  agent: string;
  emoji: string;
  label: string;
  role: string;
  first_at: string;
  running: AgentRunningDto[];
  tickets: { total: number; done: number; active: number; failed: number };
  tool_calls: Record<string, number>;
  tokens: Tokens;
  cost_usd: number | null;
  models: string[];
  success_rate: number | null;
};

export type HandoffDto = { from: string; to: string; ticket_key: string; count: number };

export type MissionAgentsDto = { agents: AgentDto[]; handoffs: HandoffDto[] };

export const listMissions = () => api<Mission[]>("/orchestra/missions");
export const getMission = (id: number) => api<MissionDetail>(`/orchestra/missions/${id}`);
/** One member of a mission's team (GET /missions/{id}/team), as the Claude sheet's Team tab lists it. */
export type TeamRow = {
  name: string;
  agent: string;
  emoji: string;
  label: string;
  state: "working" | "idle" | "released";
  tasks_done: number;
  tasks: number;
  current: { task_id: number; ticket_key: string; role: string; title: string; status: string; last_tool: string; minutes: number } | null;
  last: { task_id: number; ticket_key: string; role: string; status: string; summary: string } | null;
};

/** Everything the /claude page draws for one mission, and the seq of the last live frame (lib/mission-live.ts). */
export const getMissionSnapshot = (id: number) =>
  api<{ seq: number; detail: MissionDetail; board: BoardCard[]; agents: MissionAgentsDto; waiting: Waiting; team: TeamRow[]; notes: LeadNote[] }>(`/orchestra/missions/${id}/snapshot`);

/** The missions this page shows: their frames come down this page's stream. */
export const watchMissions = (client: string, missions: number[]) => api(`/orchestra/watch`, { method: "POST", body: { client, missions } });

export const getMissionBoard = (id: number) => api<BoardCard[]>(`/orchestra/missions/${id}/board`);
export const getMissionAgents = (id: number) => api<MissionAgentsDto>(`/orchestra/missions/${id}/agents`);
export const getMissionProgress = (id: number) => api<MissionProgress>(`/orchestra/missions/${id}/progress`);

/** A route this build's backend does not have yet: the page shows a quiet line instead of an error. */
/** A 404 from a backend that lacks the route, not the route's own "No such mission." for a mission that is gone. */
export const isMissingRoute = (error: unknown) => error instanceof ApiRequestError && error.status === 404 && !/^No such /.test(error.message);

export const createMission = (body: { title: string; repo: string; key_prefix?: string; autonomy?: "ask" | "yolo" }) =>
  api<Mission>("/orchestra/missions", { method: "POST", body: { ...body, origin: "page" } });

export const setMissionNodes = (missionId: number, nodes: string[]) =>
  api<Mission>(`/orchestra/missions/${missionId}`, { method: "PATCH", body: { nodes } });

// --- Phase 8: the panel dock's payloads (GET /missions/{id}/agents/{agent}, /tickets/{key}/inspector, /missions/{id}/waiting)

export type PlanStep = { text: string; done: boolean };

export type AgentBudget = { task_id: number; ticket_key: string; elapsed_s: number; budget_s: number; tokens_used: number; tokens_budget: number; burn: number; at_risk: boolean };

export type AgentLive = {
  task_id: number;
  session_id: number | null;
  ticket_key: string;
  role: string;
  status: string;
  plan: PlanStep[];
  plan_done: number;
  plan_total: number;
  current_step: string;
  elapsed_s: number;
  budget_s: number;
  tokens_used: number;
  tokens_budget: number;
  last_tool: string;
  stalled: boolean;
  approvals_pending: number;
};

export type AgentDetail = {
  agent: string;
  overview: {
    emoji: string;
    label: string;
    role: string;
    autonomy: string;
    models: string[];
    status: string;
    first_at: string | null;
    totals: { tickets: { total: number; done: number; active: number; failed: number }; tokens: Tokens; cost_usd: number | null; seconds: number };
    success_rate: number | null;
    budget: AgentBudget[];
  };
  tickets: { key: string; title: string; state: string; role: string; progress: Progress; points: number; cost_usd: number | null; tokens: Tokens; attempts: number; updated_at: string }[];
  live: AgentLive[];
  tools: {
    timeline: { id: number; at: string; name: string; summary: string; status: string; ok: boolean; ms: number | null; ticket_key: string; task_id: number; role: string }[];
    by_tool: Record<string, { calls: number; failures: number; avg_ms: number }>;
  };
  terminal: TerminalRun[];
  cost: {
    per_ticket: { ticket_key: string; tokens: Tokens; cost_usd: number | null; attempts: number }[];
    per_model: { model: string; calls: number; tokens: Tokens; cost_usd: number | null }[];
    series: { at: string; tokens: Tokens; cost_usd: number | null }[];
  };
};

export type TicketAttempt = {
  task_id: number;
  session_id: number | null;
  role: string;
  agent: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_s: number | null;
  tokens: Tokens;
  cost_usd: number | null;
  models: string[];
  model: string;
  commit: string;
  review: string;
};

export type TicketInspector = {
  ticket: Ticket;
  criteria: Criterion[];
  review: { verdict?: string; summary?: string; findings?: { severity?: string; text?: string; file?: string }[] } | Record<string, never>;
  blockers: { id: number; at: string; kind: string; actor: string; text: string; answered_at: string | null }[];
  attempts: TicketAttempt[];
  activity: { id: number; at: string; kind: string; actor: string; data: Record<string, unknown> }[];
  budget: { task_id: number; minutes: number; tokens_budget: number; elapsed_s: number; tokens_used: number; burn: number } | null;
};

export type TicketDiff = { stat: string; patch: string; files: string[] };

export type Waiting = {
  approvals: { message_id: number; session_id: number; task_id: number | null; agent: string; ticket_key: string; what: string; at: string }[];
  plan: { key: string; title: string }[];
  questions: { ticket_key: string; title: string; state: string; kind: string; text: string; at: string }[];
  owner_criteria: { ticket_key: string; title: string; state: string; criterion_id: string; text: string }[];
  count: number;
};

export const stopTask = (taskId: number) => api(`/orchestra/tasks/${taskId}/stop`, { method: "POST" });
export const messageTask = (taskId: number, text: string) => api(`/orchestra/tasks/${taskId}/message`, { method: "POST", body: { text } });
export const answerTicket = (key: string, text: string) => api(`/orchestra/tickets/${encodeURIComponent(key)}/answer`, { method: "POST", body: { text } });
