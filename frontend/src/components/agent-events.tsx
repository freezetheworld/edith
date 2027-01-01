"use client";

// One live connection for everything agent-related. The backend pushes every change (new messages, streamed words, status,
// goal and plan updates) over a single event stream, so the chat list, the navbar and the open chat never poll.
//
// The state lives in a small external store (lib/live-store.ts). Components subscribe to the slice they show with the
// selector hooks below, so a streamed word re-renders the one message being written, not the whole dashboard.

import { createContext, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { toastManager } from "@/components/ui/toast";
import { api } from "@/lib/api";
import type { AgentMessage, AgentSession, AgentSessionDetail, LiveRoute, Project, Source, TerminalRun, WebActivity } from "@/lib/agent";
import type { ClaudeStreamEvent, ClaudeSubagent } from "@/lib/claude";
import { createStore, evictable, type State, type Store, type Thinking } from "@/lib/live-store";
import type { Frame, MissionLive } from "@/lib/mission-live";
import { type AgentTask, getMissionSnapshot, type Mission, type Ticket, type TicketMove, type ToolPulse, watchMissions } from "@/lib/orchestra";
import type { PanelId, PanelsState } from "@/lib/panels";

export type { Thinking };

/** This page's id on the stream: the missions it watches send their frames only to it (backend live_bus.watch). */
const CLIENT =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;

/** How many chats keep their message list in memory. The ones on screen are never dropped. */
const KEEP_CHATS = 20;

type Actions = {
  watchTerminals: (id: number) => void;
  watchPanels: (id: number) => void;
  /** The chat is on screen: refresh it after a reconnect (openSession does this too, with a fetch). */
  keep: (id: number) => void;
  /** The chat left the screen: stop refreshing it on reconnect and stop announcing its panel changes. */
  unwatch: (id: number) => void;
  setPanel: (id: number, panel: PanelId, action: "open" | "close" | "move", position?: number) => Promise<void>;
  /** Lay the panels out as columns (each a stack, top to bottom), or with null hand the layout back to the default. */
  arrangePanels: (id: number, grid: string[][] | null) => Promise<void>;
  openSession: (id: number) => Promise<void>;
  loadEarlier: (id: number) => Promise<void>;
  /** Apply a session the server just returned (e.g. after a PATCH), without waiting for the event stream. */
  applySession: (session: AgentSession) => void;
  setActiveChatId: (id: number | null) => void;
  /** A view shows this mission: load its snapshot and keep it current from frames. Returns the matching unwatch. */
  watchMission: (id: number) => () => void;
  /** Read the mission's snapshot again (a frame was missed, or the stream reconnected). */
  reloadMission: (id: number) => Promise<void>;
};

type Value = { store: Store; actions: Actions };
type Internal = Value & { sync: () => Promise<void>; handle: (e: StreamEvent) => void; rewatch: () => void };

const Context = createContext<Value | null>(null);

function useValue(): Value {
  const value = useContext(Context);
  if (!value) throw new Error("agent events need <AgentEventsProvider>");
  return value;
}

/** Stable functions that change the live state. Never re-renders on its own. */
export function useAgentActions(): Actions {
  return useValue().actions;
}

/**
 * Subscribe to one slice of the live state. The selector must return something stable for unchanged state (a slice,
 * a primitive); pass `equal` when it builds a new array or object, so an unchanged result does not re-render.
 */
export function useAgentSelect<T>(select: (state: State) => T, equal: (a: T, b: T) => boolean = Object.is): T {
  const { store } = useValue();
  const cache = useRef<{ state: State; select: (state: State) => T; value: T } | null>(null);
  const read = () => {
    const state = store.getState();
    const prev = cache.current;
    if (prev && prev.state === state && prev.select === select) return prev.value;
    const value = select(state);
    // An equal result keeps its old identity, so an inline selector (new every render) does not re-render anything.
    const kept = prev && equal(prev.value, value) ? prev.value : value;
    cache.current = { state, select, value: kept };
    return kept;
  };
  return useSyncExternalStore(store.subscribe, read, read);
}

export const sameItems = <T,>(a: readonly T[], b: readonly T[]) => a.length === b.length && a.every((x, i) => Object.is(x, b[i]));

export const useSessions = () => useAgentSelect((s) => s.sessions);
export const useProjects = () => useAgentSelect((s) => s.projects);
export const useLoaded = () => useAgentSelect((s) => s.loaded);
export const useConnected = () => useAgentSelect((s) => s.connected);
export const useActiveChatId = () => useAgentSelect((s) => s.activeChatId);
export const useChatMessages = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.messages[id]));
export const useHasMore = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? false : (s.more[id] ?? false)));
export const useRoute = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.routes[id]));
export const useThinking = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.thinking[id]));
export const useWeb = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.web[id]));
export const usePanelsState = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.panels[id]));
export const useTerminals = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.terminals[id]));
export const useClaude = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.claude[id]));
const NO_SUBAGENTS: ClaudeSubagent[] = [];
/**
 * Claude's own sub-agents in a mission's lead chat, oldest first (docs/31 §13 `subagent` events). The lead chat is the
 * mission's session_id when the bus has announced the mission; otherwise the chat whose sub-agent events named it.
 */
export const useLeadSubagents = (missionId: number | null | undefined) =>
  useAgentSelect((s) => {
    if (missionId == null) return NO_SUBAGENTS;
    const root = s.orchestra.missions[missionId]?.session_id;
    if (root !== undefined && s.claude[root]?.subagents) return s.claude[root]!.subagents!;
    for (const live of Object.values(s.claude)) if (live.mission === missionId && live.subagents) return live.subagents;
    return NO_SUBAGENTS;
  });
/** Bumps when a chat's messages change (a new step, a reply), never for single streamed words. */
export const useTouched = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? 0 : (s.touched[id] ?? 0)));
/** The words streaming into one message right now. Only the message being written subscribes to this. */
export const useStreamText = (messageId: number, on: boolean) => useAgentSelect((s) => (on ? (s.stream[messageId]?.text ?? "") : ""));

/** The same per-chat slice for several chats at once (a chat and its crew), re-rendering only when one of them changes. */
export function useEach<T>(ids: readonly number[], pick: (state: State, id: number) => T): T[] {
  return useAgentSelect((s) => ids.map((id) => pick(s, id)), sameItems);
}

/** Missions as the live bus last reported them; the page merges them over its first fetch. */
export const useMissions = () => useAgentSelect((s) => s.orchestra.missions);
/** Bumps when a mission's attempts, tickets, team or notes change; an open sheet refetches its details on it. */
export const useMissionChanged = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? 0 : (s.orchestra.changed[id] ?? 0)));

/** Bumps when a mission's Design node changes. */
export const useDesignChanged = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? 0 : (s.orchestra.design[id] ?? 0)));

/**
 * One mission, live: its snapshot, kept current by the frames the stream sends while this view shows it (a frame holds
 * only changed rows; unchanged rows keep their identity). Reloads by itself after a missed frame or a reconnect.
 */
export function useMissionLive(id: number | null): MissionLive | null {
  const { actions } = useValue();
  useEffect(() => {
    if (id == null) return;
    return actions.watchMission(id);
  }, [id, actions]);
  const live = useAgentSelect((s) => (id == null ? undefined : s.orchestra.live[id]));
  const connected = useConnected();
  const stale = Boolean(live?.stale && !live.loading);
  useEffect(() => {
    if (id == null || !stale || !connected) return;
    const timer = setTimeout(() => void actions.reloadMission(id), 1500); // a failing snapshot is retried, not hammered
    return () => clearTimeout(timer);
  }, [id, stale, connected, actions]);
  return live ?? null;
}

const NO_IDS: number[] = [];
/** The attempt ids the live bus has announced for a mission, so a pulse can be drawn before /agents is refetched. */
export const useMissionTaskIds = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? NO_IDS : (s.orchestra.byMission[id] ?? NO_IDS)));
/** The last 20 tool calls of one attempt, oldest first. */
export const useTaskPulses = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? undefined : s.orchestra.pulses[id]));
/** Tickets as the live bus last saw them, keyed by key, merged over the mission detail by the page. */
export const useTickets = () => useAgentSelect((s) => s.orchestra.tickets);
const NO_MOVES: TicketMove[] = [];
/** Ticket chips the bus moved for a mission, oldest first. Empty until the move event is published. */
export const useMissionMoves = (id: number | null | undefined) => useAgentSelect((s) => (id == null ? NO_MOVES : (s.orchestra.moves[id] ?? NO_MOVES)));

/** Every pulse behind these attempts, oldest first, for the canvas's dots and flashes. */
export function useMissionPulses(ids: readonly number[]): ToolPulse[] {
  const key = ids.join(",");
  const select = useMemo(() => {
    const list = key ? key.split(",").map(Number) : [];
    return (s: State) => {
      const out: ToolPulse[] = [];
      for (const id of list) out.push(...(s.orchestra.pulses[id] ?? []));
      return out.sort((a, b) => a.at - b.at);
    };
  }, [key]);
  return useAgentSelect(select, sameItems);
}

type Legacy = {
  sessions: AgentSession[];
  projects: Project[];
  loaded: boolean;
  connected: boolean;
  revision: number;
  messagesOf: (id: number) => AgentMessage[] | undefined;
  hasMore: (id: number) => boolean;
  routeOf: (id: number) => LiveRoute | undefined;
  thinkingOf: (id: number) => Thinking | undefined;
  webOf: (id: number) => WebActivity | undefined;
  panelsOf: (id: number) => PanelsState | undefined;
  terminalsOf: (id: number) => TerminalRun[] | undefined;
  activeChatId: number | null;
} & Actions;

/**
 * The old all-in-one hook. It re-renders on every change, streamed words included, so new code should use the
 * selector hooks above; it stays for screens that are not on the hot path.
 */
export function useAgentEvents(): Legacy {
  const { actions } = useValue();
  const s = useAgentSelect((state) => state);
  return useMemo(
    () => ({
      sessions: s.sessions,
      projects: s.projects,
      loaded: s.loaded,
      connected: s.connected,
      revision: s.revision,
      messagesOf: (id) => s.messages[id],
      hasMore: (id) => s.more[id] ?? false,
      routeOf: (id) => s.routes[id],
      thinkingOf: (id) => s.thinking[id],
      webOf: (id) => s.web[id],
      panelsOf: (id) => s.panels[id],
      terminalsOf: (id) => s.terminals[id],
      activeChatId: s.activeChatId,
      ...actions,
    }),
    [s, actions],
  );
}

/** Only what screens that read reports need: a revision that changes on real changes, and whether the stream is up. */
export function useLiveUpdates() {
  const revision = useAgentSelect((s) => s.revision);
  const connected = useConnected();
  return useMemo(() => ({ revision, connected }), [revision, connected]);
}

type StreamEvent =
  | { type: "session"; session: AgentSession }
  | { type: "project"; project: Project }
  | { type: "project_deleted"; id: number }
  | { type: "deleted"; session_id: number }
  | { type: "message"; session_id: number; message: AgentMessage }
  | { type: "delta"; session_id: number; message_id: number; text: string }
  | { type: "reasoning"; session_id: number; text: string }
  | { type: "web"; session_id: number; phase: string; query?: string; sources?: Source[] }
  | { type: "panels"; session_id: number; state: PanelsState; by: string; panel: string; action: string; reason: string }
  | { type: "panels_changed" }
  | ({ type: "terminal"; session_id: number; run: string; text?: string } & ({ phase: "start"; shell: string; command: string; at: number } | { phase: "output" } | { phase: "end"; exit: number | null; note: string; ms: number; skipped: boolean }))
  | ClaudeStreamEvent
  | { type: "orchestra"; kind: "mission"; mission: Mission }
  | { type: "orchestra"; kind: "task"; mission_id: number; task: AgentTask }
  | { type: "orchestra"; kind: "ticket"; mission_id: number; ticket: Ticket }
  | { type: "orchestra"; kind: "team"; mission_id: number }
  | { type: "orchestra"; kind: "note"; mission_id: number }
  | { type: "orchestra"; kind: "design"; mission_id: number }
  | { type: "orchestra"; kind: "frame"; mission_id: number; seq: number; parts: Frame["parts"] }
  | { type: "orchestra"; kind: "tool"; mission_id: number; task_id: number; agent: string; tool: string; status?: string; ok?: boolean; at: number }
  | { type: "orchestra"; kind: "move"; mission_id: number; ticket_key: string; from_agent?: string; to_agent?: string; state?: string; at: number }
  | { type: "route"; session_id: number; phase: "start" | "fallback"; provider_id?: number; provider: string; model?: string; fell_back?: { provider: string; kind: string }[]; kind?: string; trains?: boolean; trains_note?: string };

export function AgentEventsProvider({ children }: { children: React.ReactNode }) {
  const [value] = useState<Internal>(() => {
    const store = createStore();
    const { dispatch, getState } = store;
    const opened = new Set<number>(); // chats on this screen: refreshed after a reconnect
    const panelChats = new Set<number>(); // chats on this screen: their panel changes are announced
    const terminalChats = new Set<number>();
    const recent: number[] = []; // message lists in memory, least recently opened first
    const earlier = new Set<number>(); // "load earlier" requests in flight
    const missionViews = new Map<number, number>(); // watched missions → how many views show them
    let told = ""; // the watch list the server last heard

    // The server sends a mission's frames only to pages that say they show it. Said again after every reconnect.
    const tellWatch = async (force = false) => {
      const ids = [...missionViews.keys()].sort((a, b) => a - b);
      const key = ids.join(",");
      if (!force && key === told) return;
      told = key;
      await watchMissions(CLIENT, ids).catch(() => {
        told = ""; // say it again next time
      });
    };
    const loadMission = async (id: number) => {
      dispatch({ type: "orchestra_live_begin", missionId: id });
      await tellWatch(); // frames start first, so none is lost while the snapshot loads (they are buffered)
      try {
        const snapshot = await getMissionSnapshot(id);
        if (missionViews.has(id)) dispatch({ type: "orchestra_snapshot", missionId: id, snapshot });
      } catch {
        dispatch({ type: "orchestra_live_failed", missionId: id });
      }
    };

    const remember = (id: number) => {
      const at = recent.indexOf(id);
      if (at >= 0) recent.splice(at, 1);
      recent.push(id);
      const drop = evictable(recent, KEEP_CHATS, new Set([...opened, ...(getState().activeChatId != null ? [getState().activeChatId!] : [])]));
      if (drop.length) {
        for (const gone of drop) recent.splice(recent.indexOf(gone), 1);
        dispatch({ type: "evict", ids: drop });
      }
    };

    const loadPanels = async (id: number) => {
      dispatch({ type: "panels", id, state: await api<PanelsState>(`/agent/sessions/${id}/panels`) });
    };
    const loadTerminals = async (id: number) => {
      const { runs } = await api<{ runs: TerminalRun[] }>(`/agent/sessions/${id}/terminals`);
      dispatch({ type: "terminals", id, runs });
    };
    const openSession = async (id: number) => {
      opened.add(id);
      const detail = await api<AgentSessionDetail>(`/agent/sessions/${id}`);
      const { messages, has_more, ...session } = detail;
      dispatch({ type: "messages", id, list: messages, more: has_more });
      dispatch({ type: "session", session: session as AgentSession }); // the list keeps the session, not a second copy of its messages
      remember(id);
    };

    const actions: Actions = {
      watchTerminals: (id) => {
        if (terminalChats.has(id)) return;
        terminalChats.add(id);
        void loadTerminals(id).catch(() => terminalChats.delete(id));
      },
      watchPanels: (id) => {
        panelChats.add(id);
        void loadPanels(id).catch(() => undefined);
      },
      keep: (id) => {
        opened.add(id);
      },
      unwatch: (id) => {
        opened.delete(id);
        panelChats.delete(id);
        terminalChats.delete(id);
      },
      setPanel: async (id, panel, action, position) => {
        if (action === "move" && position !== undefined) dispatch({ type: "panel_moved", id, panel, position }); // a dropped panel stays where you let go
        try {
          dispatch({ type: "panels", id, state: await api<PanelsState>(`/agent/sessions/${id}/panels`, { method: "POST", body: { panel, action, position } }) });
        } catch {
          await loadPanels(id); // the server said no: show what is true
        }
      },
      arrangePanels: async (id, grid) => {
        dispatch({ type: "panels_arranged", id, grid }); // a dropped panel stays where you let go
        try {
          const body = grid ? { action: "arrange", columns: grid } : { action: "reset" };
          dispatch({ type: "panels", id, state: await api<PanelsState>(`/agent/sessions/${id}/panels`, { method: "POST", body }) });
        } catch {
          await loadPanels(id);
        }
      },
      openSession,
      loadEarlier: async (id) => {
        const first = getState().messages[id]?.[0];
        if (!first || earlier.has(id)) return; // a double click must not prepend the same page twice
        earlier.add(id);
        try {
          const detail = await api<AgentSessionDetail>(`/agent/sessions/${id}?before=${first.id}`);
          dispatch({ type: "messages", id, list: detail.messages, more: detail.has_more, prepend: true });
        } finally {
          earlier.delete(id);
        }
      },
      applySession: (session) => dispatch({ type: "session", session }),
      setActiveChatId: (id) => dispatch({ type: "active", id }),
      watchMission: (id) => {
        const views = missionViews.get(id) ?? 0;
        missionViews.set(id, views + 1);
        if (views === 0) void loadMission(id);
        return () => {
          const left = (missionViews.get(id) ?? 1) - 1;
          if (left > 0) {
            missionViews.set(id, left);
            return;
          }
          missionViews.delete(id);
          // Keep it a moment: a view that re-mounts (a tab switch, a hot reload) should not reload the snapshot.
          setTimeout(() => {
            if (missionViews.has(id)) return;
            dispatch({ type: "orchestra_live_drop", missionId: id });
            void tellWatch();
          }, 5000);
        };
      },
      reloadMission: (id) => loadMission(id),
    };

    const sync = async () => {
      try {
        dispatch({ type: "snapshot", sessions: await api<AgentSession[]>("/agent/sessions") });
        dispatch({ type: "projects", projects: await api<Project[]>("/projects") });
        await Promise.all([...opened].map((id) => openSession(id).catch(() => undefined)));
        await Promise.all([...panelChats].map((id) => loadPanels(id).catch(() => undefined)));
        await Promise.all([...terminalChats].map((id) => loadTerminals(id).catch(() => undefined)));
      } catch {
        dispatch({ type: "connected", on: false }); // the stream is up but the truth could not be read: say so, retry soon
        setTimeout(() => {
          if (getState().connected === false) void sync().then(() => dispatch({ type: "connected", on: true }));
        }, 3000);
      }
    };

    const handle = (e: StreamEvent) => {
      if (e.type === "session") dispatch({ type: "session", session: e.session });
      else if (e.type === "project") dispatch({ type: "project", project: e.project });
      else if (e.type === "project_deleted") dispatch({ type: "project_deleted", id: e.id });
      else if (e.type === "deleted") dispatch({ type: "deleted", id: e.session_id });
      else if (e.type === "message") dispatch({ type: "message", id: e.session_id, message: e.message });
      else if (e.type === "delta") dispatch({ type: "delta", id: e.session_id, messageId: e.message_id, text: e.text });
      else if (e.type === "reasoning") dispatch({ type: "reasoning", id: e.session_id, text: e.text, at: Date.now() });
      else if (e.type === "web") dispatch({ type: "web", id: e.session_id, phase: e.phase, label: e.query, sources: e.sources });
      else if (e.type === "terminal") {
        if (e.phase === "start") dispatch({ type: "terminal", id: e.session_id, run: e.run, patch: { shell: e.shell, command: e.command, at: e.at } });
        else if (e.phase === "output") dispatch({ type: "terminal", id: e.session_id, run: e.run, patch: {}, text: e.text });
        else dispatch({ type: "terminal", id: e.session_id, run: e.run, patch: { running: false, exit: e.exit, note: e.note, ms: e.ms, skipped: e.skipped } });
      } else if (e.type === "claude") {
        dispatch({ type: "claude", id: e.session_id, event: e });
      } else if (e.type === "orchestra") {
        if (e.kind === "mission") dispatch({ type: "orchestra_mission", mission: e.mission });
        else if (e.kind === "task") dispatch({ type: "orchestra_task", missionId: e.mission_id, task: e.task });
        else if (e.kind === "ticket") dispatch({ type: "orchestra_ticket", missionId: e.mission_id, ticket: e.ticket });
        else if (e.kind === "team" || e.kind === "note") dispatch({ type: "orchestra_team", missionId: e.mission_id });
        else if (e.kind === "design") dispatch({ type: "orchestra_design", missionId: e.mission_id });
        else if (e.kind === "frame") dispatch({ type: "orchestra_frame", missionId: e.mission_id, frame: { seq: e.seq, parts: e.parts } });
        else if (e.kind === "tool")
          dispatch({
            type: "orchestra_tool",
            missionId: e.mission_id,
            taskId: e.task_id,
            pulse: { agent: e.agent, tool: e.tool, ok: e.ok ?? !["error", "failed", "denied"].includes(e.status ?? ""), at: e.at ?? Date.now() },
          });
        else if (e.kind === "move" && e.ticket_key && (e.from_agent || e.to_agent)) {
          // A no-op until the backend starts publishing moves; the chip only appears when both ends are known.
          dispatch({
            type: "orchestra_move",
            missionId: e.mission_id,
            move: {
              id: `${e.ticket_key}-${e.at}`,
              ticketKey: e.ticket_key,
              from: e.from_agent || "claude",
              to: e.to_agent || "claude",
              kind: e.state === "done" ? "done" : e.state === "failed" ? "failed" : e.from_agent ? "review" : "start",
              at: e.at,
            },
          });
        }
      } else if (e.type === "panels") {
        dispatch({ type: "panels", id: e.session_id, state: e.state });
        if (e.by === "agent" && panelChats.has(e.session_id)) {
          const title = e.state.panels.find((p) => p.id === e.panel)?.title ?? e.panel;
          const did = e.action === "open" ? "opened" : e.action === "close" ? "closed" : "moved";
          toastManager.add({ title: `The agent ${did} ${title}`, description: e.reason, type: "info" });
        }
      } else if (e.type === "panels_changed") {
        for (const id of panelChats) void loadPanels(id).catch(() => undefined);
      } else if (e.type === "route") {
        const failed = e.phase === "fallback" ? { provider: e.provider, kind: e.kind ?? "other" } : undefined;
        dispatch({ type: "route", id: e.session_id, route: { phase: e.phase, provider_id: e.provider_id, provider: e.phase === "fallback" ? "" : e.provider, model: e.model ?? "", trains: e.trains, trains_note: e.trains_note, fell_back: e.fell_back ?? [], failed } });
      }
    };

    const rewatch = () => {
      void tellWatch(true);
      for (const id of missionViews.keys()) if (getState().orchestra.live[id]?.stale) void loadMission(id);
    };

    return { store, actions, sync, handle, rewatch };
  });

  useEffect(() => {
    const { store, sync, handle, rewatch } = value;
    let source: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout>;
    let closed = false;
    const connect = () => {
      // Same-origin, through the Next proxy (see next.config.ts rewrites) — a direct connection to the
      // backend's own port fails outright whenever that port is on the browser's blocked-port list
      // (6666 is; see 12-sanctuary-tv.md for the same issue on the TV page's WebSocket).
      source = new EventSource("/api/v1/agent/events?client=" + encodeURIComponent(CLIENT));
      source.onopen = () => {
        store.dispatch({ type: "connected", on: true });
        void sync(); // after any gap, re-read the truth instead of guessing what was missed
        rewatch(); // a new stream: say again which missions this page shows, and reload any that missed frames
      };
      source.onerror = () => {
        store.dispatch({ type: "connected", on: false });
        source?.close();
        if (!closed) retry = setTimeout(connect, 2000);
      };
      source.onmessage = (event) => {
        let e: StreamEvent;
        try {
          e = JSON.parse(event.data) as StreamEvent;
        } catch {
          return; // a garbled frame is dropped; the next reconnect re-reads the truth
        }
        handle(e);
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      source?.close();
    };
  }, [value]);

  return <Context.Provider value={value}>{children}</Context.Provider>;
}
