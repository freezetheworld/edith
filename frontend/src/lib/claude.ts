// Claude Code as the Claude panel sees it: the stored session and turns, the live event shapes, and the panel's API.

import { api } from "./api";
import { foldSubagent } from "./live-store";

export type ClaudeTool = { name: string; count: number };

/** One row of a turn's transcript. Tool results are paired to their tool row by id before rendering. */
export type ClaudeEvent =
  | { kind: "text"; text: string }
  | { kind: "thinking"; text: string }
  | { kind: "tool"; id: string; name: string; input: Record<string, unknown> }
  | { kind: "tool_result"; id: string; text: string; is_error: boolean }
  | ({ kind: "subagent" } & Omit<ClaudeSubagent, "at">);

/** One of Claude's own sub-agents (its `Agent`/`Task` tool), as the backend's `subagent` events describe it (docs/31 §13). */
export type ClaudeSubagent = {
  /** The Agent/Task tool_use id. */
  id: string;
  status: "running" | "done" | "failed";
  subagent_type: string;
  description: string;
  /** Tool calls the sub-agent itself made. */
  tools: number;
  background: boolean;
  /** When this screen first saw it (ms); stored turns have no time, so a reload uses the turn's. */
  at: number;
};

export type ClaudeTurn = {
  n: number;
  by: "edith" | "person";
  session_id: string;
  prompt: string;
  result: string;
  status: "ok" | "error" | "stopped" | "timeout" | "interrupted";
  error: string;
  duration_ms: number;
  cost_usd: number;
  model: string;
  tier: string;
  tools: ClaudeTool[];
  files: string[];
  events: ClaudeEvent[];
  /** How many images the owner pasted with this prompt (docs/50). */
  images?: number;
};

export type ClaudeSession = { session_id: string; seq: number; cwd: string; model: string; at: number };

export type ClaudeRunning = {
  n: number;
  by: string;
  prompt: string;
  session_id: string;
  model: string;
  tier: string;
  at: number;
  pid?: number | null;
};

export type ClaudePrefs = { model: string; effort: string; account: string; tier: string; plan: boolean; cwd: string; add_dirs: string[] };

export type ClaudeSessionSummary = {
  session_id: string;
  at: number;
  cwd: string;
  account: string;
  model: string;
  fork_from: string;
  turns: number;
  cost_usd: number;
  first_prompt: string;
  current: boolean;
};

export type ClaudeStatus = {
  root: number;
  session: (ClaudeSession & { account?: string; fork_from?: string }) | null;
  turns: ClaudeTurn[];
  running: ClaudeRunning | null;
  can_say: boolean;
  tier: string;
  model: string;
  cwd: string;
  total_cost_usd: number;
  prefs: ClaudePrefs;
  allowed_tiers: string[];
  efforts: string[];
  accounts: string[];
  account: string;
  next_account: string;
  workspace: string;
  queue: ClaudeQueued[];
  sessions: ClaudeSessionSummary[];
  slash_commands: string[];
  live_process: boolean;
};

export type ClaudeImage = { media_type: string; data: string };
export type ClaudeFolders = { path: string; parent: string | null; workspace: string; folders: { name: string; path: string }[] };

/** The live state for one root chat, built from the SSE events the backend publishes. */
export type ClaudeLive = {
  phase: "start" | "text" | "thinking" | "tool" | "tool_result" | "end";
  n: number;
  by: string;
  prompt: string;
  model: string;
  tier: string;
  at: number;
  text: string;
  thinking: string;
  rows: ClaudeEvent[];
  status?: string;
  result?: string;
  cost_usd?: number;
  duration_ms?: number;
  tools?: ClaudeTool[];
  files?: string[];
  /** The mission this chat leads, once a sub-agent event has named it. */
  mission?: number;
  /** Claude's own sub-agents in this turn (plus any still running from an earlier one), oldest first. */
  subagents?: ClaudeSubagent[];
  /** The owner's messages waiting for Claude to be free (docs/50), once a queue event arrived. */
  queue?: ClaudeQueued[];
};

export type ClaudeQueued = { id: string; prompt: string; images: number; at: number };

/** One `{"type":"claude", ...}` frame on the dashboard's existing event stream. */
export type ClaudeStreamEvent = {
  type: "claude";
  session_id: number;
  phase: ClaudeLive["phase"] | "subagent" | "queue";
  /** Only on a queue event. */
  items?: ClaudeQueued[];
  n?: number;
  by?: string;
  prompt?: string;
  model?: string;
  tier?: string;
  at?: number;
  text?: string;
  id?: string;
  name?: string;
  input?: Record<string, unknown>;
  is_error?: boolean;
  status?: string;
  result?: string;
  cost_usd?: number;
  duration_ms?: number;
  /** The end event's per-tool counts, or a sub-agent's own tool-call count. */
  tools?: ClaudeTool[] | number;
  files?: string[];
  subagent_type?: string;
  description?: string;
  background?: boolean;
  /** Only on a lead run's sub-agent events. */
  mission?: number;
};

/** Rebuild a turn's sub-agents from its stored events (each state change is stored, so the last one per id wins). */
export function subagentsFromEvents(events: readonly ClaudeEvent[], at: number): ClaudeSubagent[] {
  let list: ClaudeSubagent[] = [];
  for (const event of events) if (event.kind === "subagent") list = foldSubagent(list, { ...event, tools: Number(event.tools) || 0 }, at);
  return list;
}

export const getClaude = (chat: number) => api<ClaudeStatus>(`/agent/sessions/${chat}/claude`);

export const sayClaude = (chat: number, prompt: string, images: ClaudeImage[] = [], now = false) =>
  api<{ started: boolean; queued: boolean; id: string; root: number }>(`/agent/sessions/${chat}/claude/say`, { method: "POST", body: { prompt, images, now } });

export const unqueueClaude = (chat: number, id: string) => api(`/agent/sessions/${chat}/claude/queue/${encodeURIComponent(id)}`, { method: "DELETE" });

export const killClaude = (chat: number) => api<{ killed: boolean }>(`/agent/sessions/${chat}/claude/kill`, { method: "POST" });

export const setClaudePrefs = (chat: number, prefs: Partial<ClaudePrefs>) => api<ClaudeStatus>(`/agent/sessions/${chat}/claude/prefs`, { method: "PUT", body: prefs });

export const resumeClaudeSession = (chat: number, sessionId: string, fork = false) =>
  api<ClaudeStatus>(`/agent/sessions/${chat}/claude/sessions/${encodeURIComponent(sessionId)}/resume`, { method: "POST", body: { fork } });

export const claudeFolders = (chat: number, path = "") => api<ClaudeFolders>(`/agent/sessions/${chat}/claude/folders?path=${encodeURIComponent(path)}`);

export const stopClaude = (chat: number) =>
  api<{ stopped: boolean }>(`/agent/sessions/${chat}/claude/stop`, { method: "POST" });

/** The owner talks to a mission's lead (docs/31 Phase 5); 409 while a lead turn runs. */
/** One thing the owner said to a busy lead: it waits unread until the lead's next tool call reads it. */
/** source: "page" = typed on this page; "api" = sent by a script or tool with the token, not the owner. */
export type LeadNote = { id: number; text: string; source?: "page" | "api"; at: string; read_at: string | null };

/** The owner talks to a mission's lead (docs/31 Phase 5). Never refused for being busy: while the lead works the words
 * are queued as a note it reads at its next step (`queued: true`). */
export const sayLead = (mission: number, prompt: string) =>
  api<{ started: boolean; queued: boolean; root: number; mission: number; note?: LeadNote }>(`/orchestra/missions/${mission}/say`, { method: "POST", body: { prompt } });

export const newClaudeSession = (chat: number) =>
  api<{ session: ClaudeSession }>(`/agent/sessions/${chat}/claude/new`, { method: "POST" });
