"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useAgentActions, useChatMessages, useEach, useLoaded, useSessions, useWeb } from "@/components/agent-events";
import { SourcesContext } from "@/components/sources-context";
import { BrowserStage } from "@/components/browser-stage";
import { useApi } from "@/hooks/use-api";
import { useLocalSetting } from "@/hooks/use-local-setting";
import type { AgentActivity, AgentMode, CrewMember, RosterAgent } from "@/lib/agent";
import type { Provider } from "@/lib/providers";
import { collectSources } from "@/lib/sources";
import { dedupe, groupSources, membersOf } from "@/lib/crew-scope";
import { useDelayedUnmount } from "@/hooks/use-delayed-unmount";
import { toastManager } from "@/components/ui/toast";
import type { PanelView } from "@/lib/panels";
import { cn } from "@/lib/utils";
import { type CodeChange, type CodeChangeDto, codeChangesOf, sinceTurn } from "@/lib/code-changes";
import { Chat } from "./chat/chat";
import type { PanelButton } from "./chat/chat-header";
import { planLayout, REM, shownPanels } from "./panels/fit";
import { type Columns, cells, columnCount, columnsFor, fitColumns, PER_COLUMN } from "./panels/grid";
import { LayoutMenu } from "./panels/layout-menu";
import { SidePanel } from "./panels/side-panel";
import { type PanelData, PanelBody, panelAuto, panelBadge, panelCount, panelIcon, panelPing, panelRem } from "./panels/registry";
import { type GridHandle, useGridDrag } from "./panels/use-grid-drag";
import { type Edge, usePanelResize, usePanelSizes } from "./panels/use-panel-resize";
import { usePanels } from "./panels/use-panels";
import { fromApi } from "./modes/modes";
import { pickChat } from "./sessions/pick-chat";
import { SessionList } from "./sessions/session-list";

const EASE = "duration-500 ease-[cubic-bezier(0.16,1,0.3,1)]";

export function AgentView() {
  const sessions = useSessions();
  const loaded = useLoaded();
  const { openSession, keep, unwatch, watchTerminals, setActiveChatId } = useAgentActions();
  const [selected, setSelected] = useState<number | "new" | null>(null);
  const [sidebar, setSidebar] = useLocalSetting<"open" | "closed">("chat-sidebar", "open"); // remembered in this browser
  const sidebarOpen = sidebar === "open";
  const sidebarMounted = useDelayedUnmount(sidebarOpen, 520); // keep the list while it slides shut
  const [fresh, setFresh] = useState<ReadonlySet<number>>(new Set()); // chats started here: shown at once, before the event stream has listed them
  const [draftProject, setDraftProject] = useState<number | null>(null);
  const modesApi = useApi<AgentMode[]>("/agent/modes");
  const modes = useMemo(() => (modesApi.data ?? []).map(fromApi), [modesApi.data]);
  // The width the chat and its panels share (the browser is one of them). The chat keeps a minimum width; panels give way (see panels/fit.ts).
  const rowRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const { sizes, setSizes } = usePanelSizes(); // widths and splits you dragged, remembered in this browser
  const [room, setRoom] = useState(0);
  const [sideBySide, setSideBySide] = useState(false);
  useEffect(() => {
    const el = rowRef.current;
    if (!el) return;
    const wide = window.matchMedia("(min-width: 1024px)");
    let frame = 0;
    // Once per frame, and only a real change: panels sliding open would otherwise set the width every frame of the animation.
    const sync = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const width = Math.round(el.getBoundingClientRect().width); // the row is flush: no outer padding to subtract
        setRoom((r) => (Math.abs(r - width) < 1 ? r : width));
        setSideBySide(wide.matches);
      });
    };
    sync();
    const observer = new ResizeObserver(sync);
    observer.observe(el);
    wide.addEventListener("change", sync);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      wide.removeEventListener("change", sync);
    };
  }, []);

  // Links like /agent#new and /agent#chat-3 (navbar, palette) pick the chat.
  useEffect(() => {
    const fromHash = () => {
      const hash = window.location.hash;
      if (hash === "#new") {
        setSelected("new");
        setDraftProject(null);
      } else if (/^#chat-\d+$/.test(hash)) setSelected(Number(hash.slice(6)));
    };
    const first = setTimeout(fromHash, 0);
    window.addEventListener("hashchange", fromHash);
    return () => {
      clearTimeout(first);
      window.removeEventListener("hashchange", fromHash);
    };
  }, []);

  // The chat you picked or just started. One that no longer exists becomes a new chat, never another chat: your next message must not land somewhere you did not choose.
  const { active, gone } = pickChat(selected, fresh, sessions, loaded);
  // Tell the global navbar which chat is open, so its provider chip is this chat's real route, not the global default.
  useEffect(() => {
    setActiveChatId(typeof active === "number" ? active : null);
  }, [active, setActiveChatId]);
  useEffect(() => {
    if (!gone) return;
    toastManager.add({ title: "That chat no longer exists", description: "This is a new chat instead.", type: "info" });
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    const reset = setTimeout(() => setSelected("new"), 0);
    return () => clearTimeout(reset);
  }, [gone]);
  const messages = useChatMessages(typeof active === "number" ? active : null);
  const panels = usePanels(active);
  // Sources: opens by itself the moment the agent starts searching (like the browser docking), until you close it yourself.
  const live = useWeb(typeof active === "number" ? active : null);
  const sources = useMemo(() => collectSources(messages, live), [messages, live]); // this chat's own, numbered as it cites them
  const sourceMap = useMemo(() => Object.fromEntries(sources.map((src) => [src.n, src])), [sources]);
  // The specialist agents this chat delegated to. Asked for once there are any (the sessions stream announces them at once),
  // and polled while any is working. The card in the chat and the Agents panel share it.
  const hasCrew = typeof active === "number" && sessions.some((x) => x.parent_id === active);
  // The crew list reloads when the crew's chats change (status, a new step) instead of polling; a slow poll is the safety net.
  const crewSignal = useMemo(() => sessions.filter((x) => x.parent_id === active).map((x) => `${x.id}:${x.status}:${x.updated_at}`).join(), [sessions, active]);
  const crewApi = useApi<CrewMember[]>(hasCrew ? `/agent/sessions/${active}/crew` : null, {
    pollMs: 30_000,
    poll: (d) => sessions.find((x) => x.id === active)?.status === "running" || d.some((m) => m.status !== "idle"),
    live: crewSignal,
  });
  const crewData = crewApi.data;
  const crew = useMemo(() => (hasCrew ? (crewData ?? []) : []), [hasCrew, crewData]);
  // Tools and Sources show the chat and every agent under it, each in its own colour. The crew's chats are opened (once) so their
  // steps and searches stream in here too.
  const isRunning = typeof active === "number" && sessions.find((x) => x.id === active)?.status === "running";
  const crewKey = crew.map((m) => m.id).join();
  useEffect(() => {
    const ids = crewKey ? crewKey.split(",").map(Number) : [];
    for (const id of ids) {
      keep(id);
      watchTerminals(id);
    }
    return () => {
      for (const id of ids) unwatch(id);
    };
  }, [crewKey, keep, unwatch, watchTerminals]);
  const members = useMemo(() => (typeof active === "number" ? membersOf(active, !!isRunning, crew) : []), [active, isRunning, crew]);
  // The chat and every agent under it, read slice by slice: a streamed word in one of them re-renders nothing here.
  const memberIds = useMemo(() => members.map((m) => m.chat), [members]);
  const memberMessages = useEach(memberIds, (s, id) => s.messages[id]);
  const memberWeb = useEach(memberIds, (s, id) => s.web[id]);
  const memberTerminals = useEach(memberIds, (s, id) => s.terminals[id]);
  const touched = useEach(memberIds, (s, id) => s.touched[id] ?? 0).reduce((a, b) => a + b, 0);
  const messagesOf = useMemo(() => {
    const map = new Map(memberIds.map((id, i) => [id, memberMessages[i]]));
    return (id: number) => map.get(id);
  }, [memberIds, memberMessages]);
  const webOf = useMemo(() => {
    const map = new Map(memberIds.map((id, i) => [id, memberWeb[i]]));
    return (id: number) => map.get(id);
  }, [memberIds, memberWeb]);
  useEffect(() => {
    for (const member of crew) if (!messagesOf(member.id)) void openSession(member.id).catch(() => undefined);
  }, [crew, messagesOf, openSession]);
  const groups = useMemo(() => groupSources(members, messagesOf, webOf), [members, messagesOf, webOf]);
  const sourceTotal = useMemo(() => dedupe(groups).length, [groups]);
  const searching = !!live?.active || groups.some((g) => g.live?.active); // this chat or any agent under it
  // Tools opens by itself the moment the chat (or an agent under it) uses a tool, like Sources and the browser, until you close it.
  const usedTools = Boolean(messages?.some((m) => m.kind === "tool")) || crew.some((m) => m.steps > 0);
  // Changes: one entry per file the chat or its agents changed. The API has the whole chat (not only the loaded page);
  // the loaded messages fill in a change the poll has not seen yet.
  // Reloaded when a step lands in this chat or its crew (the touched counter), not on a timer.
  const changesApi = useApi<CodeChangeDto[]>(typeof active === "number" ? `/agent/sessions/${active}/changes` : null, { live: touched });
  const liveChanges = useMemo(() => codeChangesOf(members, messagesOf), [members, messagesOf]);
  const changes = useMemo(() => {
    const byPath = new Map<string, CodeChange>();
    for (const change of changesApi.data ?? []) {
      byPath.set(change.path, { ...change, messageId: change.message_id, member: members.find((m) => m.chat === change.session_id) ?? members[0]! });
    }
    for (const change of liveChanges) {
      const have = byPath.get(change.path);
      if (!have || change.messageId >= have.messageId) byPath.set(change.path, { ...change, edits: Math.max(change.edits, have?.edits ?? 0) });
    }
    return [...byPath.values()].sort((a, b) => b.at.localeCompare(a.at));
  }, [changesApi.data, liveChanges, members]);
  // A new user message starts a new turn: the panel shows that turn's work, and only lights up when something changes.
  const turnStartId = useMemo(
    () => [...(messages ?? [])].reverse().find((m) => m.kind === "user" && !m.data.auto)?.id ?? 0,
    [messages],
  );
  const currentCount = useMemo(() => sinceTurn(changes, turnStartId).length, [changes, turnStartId]);
  // Every command this chat and its agents ran. Opens by itself the first time one runs, like the others, until you close it.
  useEffect(() => {
    if (typeof active === "number") watchTerminals(active);
  }, [active, watchTerminals]);
  const terminalRuns = useMemo(() => memberTerminals.flatMap((runs) => runs ?? []).sort((a, b) => a.at - b.at), [memberTerminals]);
  const running = typeof active === "number" && sessions.find((x) => x.id === active)?.status === "running";
  // One activity read for the Tools panel and the chat's context meter: reloaded as steps land, with a slow poll as the net.
  const activity = useApi<AgentActivity>(typeof active === "number" ? `/agent/sessions/${active}/activity${hasCrew ? "?crew=true" : ""}` : null, { pollMs: running ? 30_000 : undefined, live: touched });
  const reloadActivity = activity.reload;
  const reloadChanges = changesApi.reload;
  useEffect(() => {
    if (!running) void reloadActivity(); // one last look once the agent has finished
  }, [running, reloadActivity]);
  useEffect(() => {
    if (!running) void reloadChanges(); // capture the last file once the turn ends
  }, [running, reloadChanges]);
  const stepCount = members.reduce((n, m) => n + (messagesOf(m.chat)?.filter((x) => x.kind === "tool").length ?? 0), 0) || (messages?.filter((m) => m.kind === "tool").length ?? 0);

  // Every side panel comes from the server's list (each feature's FEATURE.toml plus the panels the agent published);
  // panels/registry.tsx says how each one is drawn and when it opens by itself. The browser is one of them: same cell, header,
  // edges and drag as the rest (it used to sit in a fixed column of its own on the right that could not be resized).
  const side = panels.all.filter((p) => p.id !== "chat");
  const base: PanelData = {
    messages,
    groups,
    sourceTotal: Math.max(sourceTotal, sources.length),
    searching,
    activity: activity.data,
    members,
    messagesOf,
    providers: null,
    running,
    stepCount,
    usedTools,
    changes,
    turnStartId,
    currentCount,
    crew,
    roster: [],
    terminalRuns,
    sessionId: typeof active === "number" ? active : null,
    agentBusy: sessions.some((s) => s.status === "running"),
  };
  const wanted = Object.fromEntries(side.map((p) => [p.id, panels.wants(p.id, panelAuto(p, base))])); // opening never depends on these two
  // The panels are a grid (panels/grid.ts): columns beside the chat, each a stack. Without a saved grid they sit side by side
  // while each has room and stack in pairs when it is short, so opening one more never squeezes or hides the rest.
  const wantedCount = Object.values(wanted).filter(Boolean).length;
  const layout = planLayout(room, sideBySide, "closed", wantedCount);
  const perColumn = panels.grid ? PER_COLUMN : 2;
  const chosen = shownPanels([panels.wish("chat", true), ...side.map((p) => panels.wish(p.id, wanted[p.id]!))], layout.maxPanels * perColumn, new Set(["chat"]));
  const maxColumns = panels.grid ? layout.maxPanels : Math.min(layout.maxPanels, columnCount(chosen.size - 1, layout.avail));
  const columns: Columns = fitColumns(columnsFor(panels.all.map((p) => p.id), chosen, panels.grid), maxColumns, perColumn);
  const shown = new Set(columns.flat());
  const providers = useApi<Provider[]>(shown.has("tools") ? "/providers" : null); // for the prices behind the cost meter
  const roster = useApi<RosterAgent[]>(wanted.agents ? "/agent/agents" : null);
  const data: PanelData = { ...base, providers: providers.data, roster: roster.data ?? [] };
  // Panel columns share the room: up to 22 or 24 rem on their own, less as more are shown, never under 16.
  const panelColumns = columns.filter((c) => !c.includes("chat")).length;
  const viewOf = (id: string) => side.find((p) => p.id === id);
  const usualRem = (column: string[]) => layout.panelRem(panelColumns, Math.max(...column.map((id) => { const v = viewOf(id); return v ? panelRem(v) : 16; })));
  const savedRem = (c: string[]) => Math.max(0, ...c.map((id) => sizes.w[id] ?? 0)) || null; // a width you dragged
  const wantedRem = columns.map((c) => (c.includes("chat") ? 0 : (savedRem(c) ?? usualRem(c))));
  // widths you dragged on a wider screen give way together when they no longer leave the chat its minimum
  const wantedTotal = wantedRem.reduce((a, b) => a + b, 0);
  const squeeze = Number.isFinite(layout.avail) && wantedTotal * REM > layout.avail ? layout.avail / REM / wantedTotal : 1;
  const remAt = columns.map((c, i) => (c.includes("chat") ? 0 : Math.max(16, Math.floor(wantedRem[i]! * squeeze * 4) / 4)));
  const tracksFor = (override?: { col: number; rem: number }) =>
    columns.map((c, i) => (c.includes("chat") ? `minmax(${layout.chatMinPx || 0}px, 1fr)` : `${override?.col === i ? override.rem : remAt[i]}rem`)).join(" ");
  const placed = cells(columns, sizes.h);
  const chatAt = placed.chat;
  const dragging = useGridDrag(columns, panels.arrange);
  const resizing = usePanelResize({ columns, sizes, setSizes, grid: gridRef, tracks: tracksFor, chatMinPx: layout.chatMinPx });
  const panelButtons: PanelButton[] = side.map((p) => ({
    id: p.id,
    title: p.title,
    icon: panelIcon(p.icon ?? ""),
    open: !!wanted[p.id],
    onToggle: () => panels.toggle(p.id, !wanted[p.id]),
    badge: panelBadge(p, data),
    ping: panelPing(p, data),
  }));
  const layoutMenu = side.length > 0 && typeof active === "number" && sideBySide ? (
    <LayoutMenu arrangedByPerson={panels.arrangedByPerson} columns={columns} grid={panels.grid} onArrange={panels.arrange} />
  ) : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <aside
        aria-hidden={!sidebarOpen || undefined}
        aria-label="Chats"
        className={cn(
          "min-h-0 min-w-0 w-full flex-col border-b bg-card p-3 lg:h-full lg:shrink-0 lg:border-b-0 lg:overflow-hidden lg:transition-[width,padding,border-width,opacity]",
          EASE,
          sidebarOpen ? "flex lg:w-64 lg:border-e lg:opacity-100" : "hidden lg:flex lg:w-0 lg:border-e-0 lg:p-0 lg:opacity-0",
        )}
        id="chat-sidebar"
        inert={!sidebarOpen || undefined}
      >
        {sidebarMounted && (
          <SessionList
            active={active}
            onNewChat={(projectId) => {
              setDraftProject(projectId);
              setSelected("new");
            }}
            onRemoved={(id) => {
              if (active === id) setSelected(null);
            }}
            onSelect={setSelected}
          />
        )}
      </aside>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2 lg:flex-row lg:justify-center lg:gap-0" ref={rowRef}>
      <div
        className={cn("flex min-h-0 min-w-0 overflow-hidden bg-card lg:flex-[1_1_0%] lg:grid lg:transition-[grid-template-columns]", EASE)}
        style={sideBySide ? { gridTemplateColumns: tracksFor(), gridTemplateRows: "minmax(0, 1fr)" } : undefined}
        ref={gridRef}
      >
        <SourcesContext.Provider value={sourceMap}>
        <div
          className={cn("flex min-h-0 min-w-0 flex-1 flex-col", chatAt && chatAt.col > 1 && "border-s border-divider")}
          data-panel-cell="chat"
          style={{ gridColumn: chatAt?.col, gridRow: 1, minWidth: layout.chatMinPx || undefined }}
        >
        <Chat
          dragHandle={dragging.handle("chat")}
          layoutMenu={layoutMenu}
          onToggleSidebar={() => setSidebar(sidebarOpen ? "closed" : "open")}
          panelButtons={panelButtons}
          sidebarOpen={sidebarOpen}
          crew={crew}
          activity={activity.data}
          key={active}
          onCreated={(id) => {
            if (id !== 0) setFresh((prev) => new Set(prev).add(id));
            setSelected(id === 0 ? "new" : id);
          }}
          onDeleted={() => setSelected(null)}
          projectId={active === "new" ? draftProject : null}
          sessionId={active === "new" ? null : active}
          modes={modes}
          onModesChanged={modesApi.reload}
        />
        </div>
        </SourcesContext.Provider>
        {side.map((p) => {
          const at = placed[p.id];
          return at ? (
            <PanelCell
              at={at}
              data={data}
              drag={dragging.handle(p.id)}
              edges={resizing.edges(p.id)}
              key={p.id}
              onClose={() => panels.toggle(p.id, false)}
              onResize={(edge, e) => resizing.begin(p.id, edge, e)}
              onResetSize={(edge) => resizing.reset(p.id, edge)}
              view={p}
            />
          ) : null;
        })}
      </div>
      {/* Below lg the grid's panels are hidden; the browser keeps showing under the chat there, as it did before it joined
          the grid (docs/37). */}
      {!sideBySide && wanted.browser && (
        <div className="h-[28rem] min-h-0 lg:hidden">
          <BrowserStage agentBusy={data.agentBusy} className="h-full" onClose={() => panels.toggle("browser", false)} sessionId={data.sessionId} />
        </div>
      )}
      </div>
    </div>
  );
}

const EDGE_STYLE: Record<Edge, string> = {
  left: "inset-y-0 -start-1 w-2 cursor-ew-resize",
  right: "inset-y-0 -end-1 w-2 cursor-ew-resize",
  top: "inset-x-0 -top-1 h-2 cursor-ns-resize",
  bottom: "inset-x-0 -bottom-1 h-2 cursor-ns-resize",
  "top-left": "-start-1 -top-1 size-3 cursor-nwse-resize",
  "top-right": "-end-1 -top-1 size-3 cursor-nesw-resize",
  "bottom-left": "-start-1 -bottom-1 size-3 cursor-nesw-resize",
  "bottom-right": "-end-1 -bottom-1 size-3 cursor-nwse-resize",
};

/** One panel's cell in the grid: a divider on its left unless it is the first column, and above it unless it tops its
 * stack; it sits at its share of the column's height, with a grip on every side it can be resized from. */
function PanelCell({ view, data, at, drag, edges, onClose, onResize, onResetSize }: { view: PanelView; data: PanelData; at: { col: number; top: number; height: number; index: number }; drag: GridHandle; edges: Edge[]; onClose: () => void; onResize: (edge: Edge, e: React.PointerEvent) => void; onResetSize: (edge: Edge) => void }) {
  return (
    <div
      className={cn("anim-slide-right relative hidden min-h-0 min-w-0 self-start lg:block", at.index > 0 && "border-t border-divider")}
      data-panel-cell={view.id}
      style={{ gridColumn: at.col, gridRow: 1, top: `${at.top}%`, height: `${at.height}%` }}
    >
      <div className="h-full overflow-hidden">
        <SidePanel count={panelCount(view, data)} divided={at.col > 1} icon={panelIcon(view.icon ?? "")} onClose={onClose} title={view.title} {...drag}>
          <PanelBody data={data} view={view} />
        </SidePanel>
      </div>
      {edges.map((edge) => (
        <div
          aria-hidden="true"
          className={cn("absolute z-10 touch-none transition-colors hover:bg-brand/40", EDGE_STYLE[edge])}
          key={edge}
          onDoubleClick={() => onResetSize(edge)}
          onPointerDown={(e) => onResize(edge, e)}
          title="Drag to resize; double-click to reset"
        />
      ))}
    </div>
  );
}
