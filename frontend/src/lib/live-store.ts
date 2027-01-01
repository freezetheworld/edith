// The live agent state as a small external store: one reducer, and components subscribe to just the slice they show.
// Streamed words are kept apart from the message list (`stream`), so a token re-renders the one message being written,
// not the chat, the navbar and every panel. Pure: no React, no fetch; tested in test/live-store.test.ts.

import type { AgentMessage, AgentSession, LiveRoute, Project, Source, TerminalRun, WebActivity } from "./agent";
import type { ClaudeLive, ClaudeStreamEvent, ClaudeSubagent } from "./claude";
import type { AgentTask, Mission, Ticket, TicketMove, ToolPulse } from "./orchestra";
import { beginLoad, type Frame, frameArrived, loadFailed, type MissionLive, type MissionParts, snapshotArrived } from "./mission-live.ts";
import type { PanelId, PanelsState } from "./panels";

export type Thinking = { text: string; since: number };

/** The orchestra slice: missions, attempts and tickets as the live bus reports them, plus the tool pulses to draw. */
export type OrchestraState = {
  missions: Record<number, Mission>;
  tasks: Record<number, AgentTask>;
  byMission: Record<number, number[]>;
  tickets: Record<string, Ticket>;
  /** A ring buffer of the last 20 tool calls for each attempt, so a node can flash without keeping its own history. */
  pulses: Record<number, ToolPulse[]>;
  /** Ticket chips the bus has moved, newest last, for the canvas. */
  moves: Record<number, TicketMove[]>;
  sessionToTask: Record<number, number>;
  /** Bumped for a mission when a task, ticket, team member or note changes: an open sheet refetches its details on it. */
  changed: Record<number, number>;
  /** Missions the page watches, kept current by snapshot + frames (lib/mission-live.ts). */
  live: Record<number, MissionLive>;
  /** Bumped when a mission's Design node changes (images, connection, plan). */
  design: Record<number, number>;
};

export const EMPTY_ORCHESTRA: OrchestraState = {
  missions: {},
  tasks: {},
  byMission: {},
  tickets: {},
  pulses: {},
  moves: {},
  sessionToTask: {},
  changed: {},
  live: {},
  design: {},
};

export type State = {
  sessions: AgentSession[];
  projects: Project[];
  messages: Record<number, AgentMessage[]>;
  more: Record<number, boolean>;
  /** Text streamed into a message that is still being written, keyed by message id. Every chat's deltas land here,
   * even a chat nobody has opened, so opening one mid-answer shows the words already written (the server keeps
   * a streaming row empty until the reply is done). */
  stream: Record<number, { session: number; text: string }>;
  routes: Record<number, LiveRoute>;
  web: Record<number, WebActivity>;
  /** The hidden thinking a model is streaming before its answer: live only, dropped when the answer starts. */
  thinking: Record<number, Thinking>;
  panels: Record<number, PanelsState>;
  terminals: Record<number, TerminalRun[]>;
  claude: Record<number, ClaudeLive>;
  orchestra: OrchestraState;
  connected: boolean;
  loaded: boolean;
  /** Bumped when something analytics reports on changes. Word-by-word deltas are deliberately not counted. */
  revision: number;
  /** Bumped per chat when its messages change (not per word): panels that read reports reload on it. */
  touched: Record<number, number>;
  activeChatId: number | null;
};

export const EMPTY: State = {
  sessions: [],
  projects: [],
  messages: {},
  more: {},
  stream: {},
  routes: {},
  web: {},
  thinking: {},
  panels: {},
  terminals: {},
  claude: {},
  orchestra: EMPTY_ORCHESTRA,
  connected: false,
  loaded: false,
  revision: 0,
  touched: {},
  activeChatId: null,
};

export type Action =
  | { type: "snapshot"; sessions: AgentSession[] }
  | { type: "session"; session: AgentSession }
  | { type: "projects"; projects: Project[] }
  | { type: "project"; project: Project }
  | { type: "project_deleted"; id: number }
  | { type: "deleted"; id: number }
  | { type: "messages"; id: number; list: AgentMessage[]; more: boolean; prepend?: boolean }
  | { type: "evict"; ids: number[] }
  | { type: "message"; id: number; message: AgentMessage }
  | { type: "delta"; id: number; messageId: number; text: string }
  | { type: "reasoning"; id: number; text: string; at: number }
  | { type: "route"; id: number; route: LiveRoute }
  | { type: "web"; id: number; phase: string; label?: string; sources?: Source[] }
  | { type: "panels"; id: number; state: PanelsState }
  | { type: "panel_moved"; id: number; panel: PanelId; position: number }
  | { type: "panels_arranged"; id: number; grid: string[][] | null }
  | { type: "terminals"; id: number; runs: TerminalRun[] }
  | { type: "terminal"; id: number; run: string; patch: Partial<TerminalRun>; text?: string }
  | { type: "claude"; id: number; event: ClaudeStreamEvent }
  | { type: "orchestra_mission"; mission: Mission }
  | { type: "orchestra_task"; missionId: number; task: AgentTask }
  | { type: "orchestra_ticket"; missionId: number; ticket: Ticket }
  | { type: "orchestra_team"; missionId: number }
  | { type: "orchestra_design"; missionId: number }
  | { type: "orchestra_live_begin"; missionId: number }
  | { type: "orchestra_snapshot"; missionId: number; snapshot: MissionParts & { seq: number } }
  | { type: "orchestra_live_failed"; missionId: number }
  | { type: "orchestra_frame"; missionId: number; frame: Frame }
  | { type: "orchestra_live_drop"; missionId: number }
  | { type: "orchestra_tool"; missionId: number; taskId: number; pulse: ToolPulse }
  | { type: "orchestra_move"; missionId: number; move: TicketMove }
  | { type: "connected"; on: boolean }
  | { type: "active"; id: number | null };

/** The state with one watched mission replaced; the same state when nothing changed (no re-render). */
function withLive(state: State, missionId: number, next: MissionLive | undefined): State {
  const have = state.orchestra.live[missionId];
  if (next === undefined || next === have) return state;
  return { ...state, orchestra: { ...state.orchestra, live: { ...state.orchestra.live, [missionId]: next } } };
}

const byRecent = (a: AgentSession, b: AgentSession) => Number(b.pinned) - Number(a.pinned) || b.updated_at.localeCompare(a.updated_at);

function without<T>(map: Record<number, T>, id: number): Record<number, T> {
  if (!(id in map)) return map;
  const next = { ...map };
  delete next[id];
  return next;
}

const touch = (state: State, id: number) => ({ ...state.touched, [id]: (state.touched[id] ?? 0) + 1 });

const SUBAGENT_STATUS = new Set<ClaudeSubagent["status"]>(["running", "done", "failed"]);

// Lives here, not in claude.ts, so the node tests can import the store without the api client.
/** Fold one sub-agent state into the list: a known id is updated in place, a new one is appended. */
export function foldSubagent(list: readonly ClaudeSubagent[], next: Omit<ClaudeSubagent, "at">, at: number): ClaudeSubagent[] {
  const status = SUBAGENT_STATUS.has(next.status) ? next.status : "running";
  const index = list.findIndex((item) => item.id === next.id);
  if (index === -1) return [...list, { ...next, status, at }];
  const have = list[index]!;
  const merged = { ...have, ...next, status, tools: Math.max(have.tools, next.tools), at: have.at };
  return [...list.slice(0, index), merged, ...list.slice(index + 1)];
}

function blankClaude(event: ClaudeStreamEvent): ClaudeLive {
  return {
    phase: "start",
    n: event.n ?? 1,
    by: event.by ?? "edith",
    prompt: event.prompt ?? "",
    model: event.model ?? "",
    tier: event.tier ?? "",
    at: event.at ?? Date.now(),
    text: "",
    thinking: "",
    rows: [],
  };
}

/** Text and thinking arrive as many small deltas: fold them into the row already being written. */
function addClaudeRow(rows: ClaudeLive["rows"], row: ClaudeLive["rows"][number]): ClaudeLive["rows"] {
  const last = rows.at(-1);
  if (last?.kind === "text" && row.kind === "text") return [...rows.slice(0, -1), { ...last, text: (last.text + row.text).slice(-120_000) }];
  if (last?.kind === "thinking" && row.kind === "thinking") return [...rows.slice(0, -1), { ...last, text: (last.text + row.text).slice(-120_000) }];
  return [...rows, row];
}

/**
 * A fresh page from the server, folded into what this screen already has. The server's newest page is the truth for
 * the ids it covers; older pages you loaded with "Load earlier" stay, and messages newer than the page (they arrived
 * on the stream while it was being read) stay too.
 */
export function mergeSnapshot(have: AgentMessage[] | undefined, page: AgentMessage[]): AgentMessage[] {
  if (!have?.length || !page.length) return page.length ? page : (have ?? []);
  const first = page[0]!.id;
  const last = page.at(-1)!.id;
  const older = have.filter((m) => m.id < first);
  const newer = have.filter((m) => m.id > last);
  return [...older, ...page, ...newer];
}

/** What a message shows: its stored text plus anything still streaming into it. */
export function shownContent(message: AgentMessage, stream: State["stream"]): string {
  if (!message.data.streaming) return message.content;
  return message.content + (stream[message.id]?.text ?? "");
}

export function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "snapshot":
      return { ...state, sessions: [...action.sessions].sort(byRecent), loaded: true, revision: state.revision + 1 };
    case "session": {
      const rest = state.sessions.filter((s) => s.id !== action.session.id);
      return { ...state, sessions: [action.session, ...rest].sort(byRecent), revision: state.revision + 1 };
    }
    case "projects":
      return { ...state, projects: [...action.projects].sort((a, b) => a.name.localeCompare(b.name)) };
    case "project": {
      const rest = state.projects.filter((p) => p.id !== action.project.id);
      return { ...state, projects: [...rest, action.project].sort((a, b) => a.name.localeCompare(b.name)) };
    }
    case "project_deleted":
      return { ...state, projects: state.projects.filter((p) => p.id !== action.id) };
    case "deleted": {
      const stream = Object.fromEntries(Object.entries(state.stream).filter(([, s]) => s.session !== action.id));
      return {
        ...state,
        sessions: state.sessions.filter((s) => s.id !== action.id),
        messages: without(state.messages, action.id),
        more: without(state.more, action.id),
        thinking: without(state.thinking, action.id),
        terminals: without(state.terminals, action.id),
        claude: without(state.claude, action.id),
        stream,
        revision: state.revision + 1,
      };
    }
    case "messages": {
      const have = state.messages[action.id];
      const list = action.prepend ? [...action.list.filter((m) => !have?.some((h) => h.id === m.id)), ...(have ?? [])] : mergeSnapshot(have, action.list);
      // Keep the "load earlier" flag of the oldest page this screen holds, not of the newest page just re-read.
      const keptOlder = !action.prepend && have?.length && action.list.length && have[0]!.id < action.list[0]!.id;
      const more = keptOlder ? (state.more[action.id] ?? false) : action.more;
      // A message the server says is finished no longer needs its streamed words.
      let stream = state.stream;
      for (const m of action.list) if (!m.data.streaming && m.id in stream) stream = without(stream, m.id);
      return { ...state, messages: { ...state.messages, [action.id]: list }, more: { ...state.more, [action.id]: more }, stream, touched: touch(state, action.id) };
    }
    case "evict": {
      const messages = { ...state.messages };
      const more = { ...state.more };
      const terminals = { ...state.terminals };
      const claude = { ...state.claude };
      for (const id of action.ids) {
        delete messages[id];
        delete more[id];
        delete terminals[id];
        delete claude[id];
      }
      return { ...state, messages, more, terminals, claude };
    }
    case "message": {
      const have = state.messages[action.id];
      const thinking = without(state.thinking, action.id); // a round finished (reply, tool call or notice): the thinking that led to it is over
      const stream = action.message.data.streaming ? state.stream : without(state.stream, action.message.id);
      if (!have) return { ...state, thinking, stream, revision: state.revision + 1, touched: touch(state, action.id) }; // a chat nobody has opened; analytics and reports still see the change
      const at = have.findIndex((m) => m.id === action.message.id);
      const list = at >= 0 ? have.map((m, i) => (i === at ? action.message : m)) : [...have, action.message];
      return { ...state, messages: { ...state.messages, [action.id]: list }, thinking, stream, revision: state.revision + 1, touched: touch(state, action.id) };
    }
    case "delta": {
      const prev = state.stream[action.messageId];
      return {
        ...state,
        thinking: without(state.thinking, action.id), // the answer has started: stop showing what it was thinking
        stream: { ...state.stream, [action.messageId]: { session: action.id, text: (prev?.text ?? "") + action.text } },
      };
    }
    case "reasoning": {
      const prev = state.thinking[action.id];
      return {
        ...state,
        thinking: { ...state.thinking, [action.id]: { text: ((prev?.text ?? "") + action.text).slice(-4000), since: prev?.since ?? action.at } },
      };
    }
    case "route":
      // A new model call: what the last one thought is done.
      return { ...state, routes: { ...state.routes, [action.id]: action.route }, thinking: without(state.thinking, action.id) };
    case "web": {
      const prev = state.web[action.id] ?? { label: "", active: false, sources: {} };
      const sources = { ...prev.sources };
      for (const source of action.sources ?? []) sources[source.n] = { ...sources[source.n], ...source };
      const active = action.phase !== "done";
      const label = action.phase === "search" ? `Searching: ${action.label ?? ""}` : action.phase === "reading" ? `Reading ${action.label ?? ""}` : prev.label;
      return { ...state, web: { ...state.web, [action.id]: { label, active, sources } } };
    }
    case "terminals":
      return { ...state, terminals: { ...state.terminals, [action.id]: action.runs } };
    case "terminal": {
      const runs = state.terminals[action.id];
      if (!runs) return state; // a chat nobody is watching; its history loads when it is
      const known = runs.some((r) => r.id === action.run);
      const fresh: TerminalRun = { id: action.run, session_id: action.id, shell: "", command: "", user: "", host: "", cwd: "", at: Date.now(), output: "", running: true, exit: null, note: "", ms: null, skipped: false };
      const next = (known ? runs : [...runs, fresh]).map((r) => (r.id === action.run ? { ...r, ...action.patch, output: (r.output + (action.text ?? "")).slice(-200_000) } : r));
      return { ...state, terminals: { ...state.terminals, [action.id]: next } };
    }
    case "claude": {
      const event = action.event;
      const live = state.claude[action.id] ?? blankClaude(event);
      let next: ClaudeLive;
      if (event.phase === "queue") {
        // docs/50: the owner's queued messages changed; the run's own phase does not.
        next = { ...live, queue: event.items ?? [] };
      } else if (event.phase === "subagent") {
        // A sub-agent changes state (docs/31 §13): its node list moves, the run's own phase does not.
        if (!event.id) return state;
        const sub = {
          id: event.id,
          status: (event.status ?? "running") as "running" | "done" | "failed",
          subagent_type: event.subagent_type ?? "",
          description: event.description ?? "",
          tools: typeof event.tools === "number" ? event.tools : 0,
          background: Boolean(event.background),
        };
        next = { ...live, mission: event.mission ?? live.mission, subagents: foldSubagent(live.subagents ?? [], sub, Date.now()) };
      } else if (event.phase === "start") {
        // A new lead turn: finished sub-agents of the last turn leave the canvas, background ones still running stay.
        const carried = (live.subagents ?? []).filter((item) => item.status === "running");
        next = { ...blankClaude(event), mission: live.mission, subagents: carried.length ? carried : undefined, queue: live.queue };
      }
      else if (event.phase === "text") next = { ...live, phase: "text", text: (live.text + (event.text ?? "")).slice(-120_000), rows: addClaudeRow(live.rows, { kind: "text", text: event.text ?? "" }) };
      else if (event.phase === "thinking") next = { ...live, phase: "thinking", thinking: (live.thinking + (event.text ?? "")).slice(-120_000), rows: addClaudeRow(live.rows, { kind: "thinking", text: event.text ?? "" }) };
      else if (event.phase === "tool") next = { ...live, phase: "tool", rows: addClaudeRow(live.rows, { kind: "tool", id: event.id ?? "", name: event.name ?? "tool", input: event.input ?? {} }) };
      else if (event.phase === "tool_result") next = { ...live, phase: "tool_result", rows: addClaudeRow(live.rows, { kind: "tool_result", id: event.id ?? "", text: event.text ?? "", is_error: Boolean(event.is_error) }) };
      else next = { ...live, phase: "end", status: event.status ?? live.status, result: event.result ?? live.result, cost_usd: event.cost_usd ?? live.cost_usd, duration_ms: event.duration_ms ?? live.duration_ms, tools: Array.isArray(event.tools) ? event.tools : live.tools, files: event.files ?? live.files };
      return { ...state, claude: { ...state.claude, [action.id]: next } };
    }
    case "orchestra_mission": {
      const have = state.orchestra.missions[action.mission.id];
      return {
        ...state,
        orchestra: { ...state.orchestra, missions: { ...state.orchestra.missions, [action.mission.id]: { ...have, ...action.mission } } },
      };
    }
    case "orchestra_task": {
      const { missionId, task } = action;
      const ids = state.orchestra.byMission[missionId] ?? [];
      const byMission = ids.includes(task.id) ? ids : [...ids, task.id].sort((a, b) => a - b);
      const sessionToTask = task.session_id == null ? state.orchestra.sessionToTask : { ...state.orchestra.sessionToTask, [task.session_id]: task.id };
      return {
        ...state,
        orchestra: {
          ...state.orchestra,
          tasks: { ...state.orchestra.tasks, [task.id]: task },
          byMission: { ...state.orchestra.byMission, [missionId]: byMission },
          sessionToTask,
          changed: { ...state.orchestra.changed, [missionId]: (state.orchestra.changed[missionId] ?? 0) + 1 },
        },
      };
    }
    case "orchestra_ticket": {
      const { missionId, ticket } = action;
      return {
        ...state,
        orchestra: {
          ...state.orchestra,
          tickets: { ...state.orchestra.tickets, [ticket.key]: ticket },
          changed: { ...state.orchestra.changed, [missionId]: (state.orchestra.changed[missionId] ?? 0) + 1 },
        },
      };
    }
    case "orchestra_team": {
      // A team member joined or left: nothing to store, the page refetches /agents on the bump.
      const { missionId } = action;
      return { ...state, orchestra: { ...state.orchestra, changed: { ...state.orchestra.changed, [missionId]: (state.orchestra.changed[missionId] ?? 0) + 1 } } };
    }
    case "orchestra_design": {
      const { missionId } = action;
      return { ...state, orchestra: { ...state.orchestra, design: { ...state.orchestra.design, [missionId]: (state.orchestra.design[missionId] ?? 0) + 1 } } };
    }
    case "orchestra_live_begin":
      return withLive(state, action.missionId, beginLoad(state.orchestra.live[action.missionId]));
    case "orchestra_snapshot":
      return withLive(state, action.missionId, snapshotArrived(state.orchestra.live[action.missionId], action.snapshot));
    case "orchestra_live_failed":
      return withLive(state, action.missionId, loadFailed(state.orchestra.live[action.missionId]));
    case "orchestra_frame":
      return withLive(state, action.missionId, frameArrived(state.orchestra.live[action.missionId], action.frame));
    case "orchestra_live_drop": {
      if (!(action.missionId in state.orchestra.live)) return state;
      const live = Object.fromEntries(Object.entries(state.orchestra.live).filter(([id]) => Number(id) !== action.missionId));
      return { ...state, orchestra: { ...state.orchestra, live } };
    }
    case "orchestra_tool": {
      const list = state.orchestra.pulses[action.taskId] ?? [];
      return {
        ...state,
        orchestra: {
          ...state.orchestra,
          pulses: { ...state.orchestra.pulses, [action.taskId]: [...list, action.pulse].slice(-20) },
        },
      };
    }
    case "orchestra_move": {
      const list = state.orchestra.moves[action.missionId] ?? [];
      return {
        ...state,
        orchestra: { ...state.orchestra, moves: { ...state.orchestra.moves, [action.missionId]: [...list, action.move].slice(-20) } },
      };
    }
    case "panels":
      return { ...state, panels: { ...state.panels, [action.id]: action.state } };
    case "panel_moved": {
      const have = state.panels[action.id];
      const moved = have?.panels.find((p) => p.id === action.panel);
      if (!have || !moved) return state;
      const rest = have.panels.filter((p) => p !== moved);
      rest.splice(action.position, 0, moved);
      return { ...state, panels: { ...state.panels, [action.id]: { ...have, panels: rest, grid: null } } };
    }
    case "panels_arranged": {
      const have = state.panels[action.id];
      if (!have) return state;
      return { ...state, panels: { ...state.panels, [action.id]: { ...have, grid: action.grid, grid_by: action.grid ? "person" : null } } };
    }
    case "connected": {
      if (state.connected === action.on) return state;
      if (action.on) return { ...state, connected: true };
      // Frames sent while the stream is down are lost: every watched mission reloads its snapshot on reconnect.
      const live = Object.fromEntries(Object.entries(state.orchestra.live).map(([id, mission]) => [id, { ...mission, stale: true }]));
      return { ...state, connected: false, orchestra: { ...state.orchestra, live } };
    }
    case "active":
      return state.activeChatId === action.id ? state : { ...state, activeChatId: action.id };
  }
}

/** Least-recently-opened chats beyond `keep` whose message lists can be dropped. The open ones are never dropped. */
export function evictable(order: readonly number[], keep: number, pinned: ReadonlySet<number>): number[] {
  const candidates = order.filter((id) => !pinned.has(id));
  const excess = order.length - keep;
  return excess > 0 ? candidates.slice(0, excess) : [];
}

export type Store = {
  getState: () => State;
  dispatch: (action: Action) => void;
  subscribe: (listener: () => void) => () => void;
};

export function createStore(initial: State = EMPTY): Store {
  let state = initial;
  const listeners = new Set<() => void>();
  return {
    getState: () => state,
    dispatch: (action) => {
      const next = reduce(state, action);
      if (next === state) return;
      state = next;
      for (const listener of listeners) listener();
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
