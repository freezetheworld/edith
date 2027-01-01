"use client";

// The /claude page: real missions on the left, one of three centre views (Map · Board · Agents) with a sheet for whatever
// is selected, and one rail of mission lists (Board · Waiting · Nodes) on the right. The open mission is live
// (useMissionLive): one snapshot, then the stream's frames, which carry only the rows that changed, a few times a
// second at most. Nothing here polls. ?demo=1 still draws the fake Map feed (viewport/demo.ts) for development.

import { BellIcon, KanbanIcon, PlusIcon, ShapesIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useApi } from "@/hooks/use-api";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { useClaude, useConnected, useLeadSubagents, useMissionChanged, useMissionLive, useMissionMoves, useMissionPulses, useMissions, useMissionTaskIds, useTickets } from "@/components/agent-events";
import { SegmentedControl } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { formatUsd } from "@/lib/monitor";
import type { AgentDto, AgentTask, Mission, Ticket } from "@/lib/orchestra";
import { cn } from "@/lib/utils";
import { AgentsTable } from "./agents-table";
import { NewMissionDialog } from "./panels/new-mission-dialog";
import { DesignSheet, useDesign, useDesignPaste } from "./panels/design-panel";
import { NodesPanel } from "./panels/nodes-panel";
import { AgentSheet, ClaudeSheet } from "./panels/spotlight";
import { TicketSheet } from "./panels/ticket-panel";
import { WaitingPanel } from "./panels/waiting-panel";
import { Board, boardRows, CompactBoard } from "./board";
import { Canvas } from "./viewport/canvas";
import { LEAD_ID } from "./viewport/fan.ts";
import { advanceDemo, createDemo, demoViewport } from "./viewport/demo";
import { viewportFromAgents, type ClaudeLead, type ViewportData } from "./viewport/types";

const EMPTY: ViewportData = {
  lead: { sessionId: 0, title: "No mission yet", status: "idle", running: false, agents: 0, ticketsDone: 0, ticketsTotal: 0, costUsd: 0, pending: 0 },
  agents: [],
  handoffs: [],
  pulses: [],
  moves: [],
};

const VIEWS = [
  { value: "map", label: "Map" },
  { value: "board", label: "Board" },
  { value: "agents", label: "Agents" },
] as const;
type View = (typeof VIEWS)[number]["value"];

const money = (usd: number | null | undefined) => (usd === null || usd === undefined ? "no price" : formatUsd(usd));
const count = (mission: Mission | null, state: string) => mission?.counts?.[state] ?? 0;

/** One crew row as a canvas node, cached per row object: the store keeps a row that no frame changed as the same object,
 * so its node data stays the same object too and the memoised card skips its render. */
const nodeCache = new WeakMap<AgentDto, { key: string; node: ViewportData["agents"][number] }>();
function nodeFor(row: AgentDto, lead: ClaudeLead, tasks: AgentTask[]): ViewportData["agents"][number] {
  const mine = tasks.filter((task) => task.agent === row.agent);
  const last = [...mine].reverse().find((task) => task.metrics.last_tool || task.result.answer);
  const stalled = mine.some((task) => task.stalled);
  const needsYou = mine.some((task) => task.metrics.needs_you || task.status === "waiting");
  const lastTool = last?.metrics.last_tool || "";
  const key = `${stalled}|${needsYou}|${lastTool}`;
  const have = nodeCache.get(row);
  if (have && have.key === key) return have.node;
  const base = viewportFromAgents(lead, { agents: [row], handoffs: [] }).agents[0]!;
  const node = { ...base, stalled, needsYou, lastTool: lastTool || base.lastTool };
  nodeCache.set(row, { key, node });
  return node;
}

type HashPick = { mission: number | null; agent: string | null; ticket: string | null };

/** #m-3, #m-3/a-forge, #m-3/SAN-12 (§15.4). */
function parseHash(hash: string): HashPick {
  const [head, tail] = hash.replace(/^#/, "").split("/");
  const match = /^m-(\d+)$/.exec(head ?? "");
  const mission = match ? Number(match[1]) : null;
  if (!tail) return { mission, agent: null, ticket: null };
  if (tail.startsWith("a-")) return { mission, agent: tail.slice(2), ticket: null };
  return { mission, agent: null, ticket: decodeURIComponent(tail) };
}

function MissionRow({ mission, active, progress, onSelect }: { mission: Mission; active: boolean; progress?: number; onSelect: () => void }) {
  const done = progress ?? mission.progress;
  const live = ["running", "starting", "waiting"].some((state) => count(mission, state) > 0);
  return (
    <button
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex flex-col gap-1 rounded-lg border px-2.5 py-2 text-start outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring",
        active ? "border-brand/50 bg-background" : "border-transparent hover:bg-accent/50",
      )}
      onClick={onSelect}
      type="button"
    >
      <span className="flex w-full items-center gap-1.5">
        <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", live ? "bg-success" : "bg-muted-foreground/40")} />
        <span className="min-w-0 truncate font-medium text-xs">{mission.title}</span>
      </span>
      <span className="flex w-full items-center gap-1.5 text-[10px] text-muted-foreground tabular-nums">
        <span>{mission.status === "active" ? mission.origin : mission.status}</span>
        <span>·</span>
        <span>{done === undefined ? "—" : `${Math.round(done)}%`}</span>
        <span>·</span>
        <span>{money(mission.cost_usd)}</span>
        {(mission.tasks ?? 0) > 0 && <span className="ms-auto">{mission.tasks} attempts</span>}
      </span>
    </button>
  );
}

// The right side is ONE rail of mission lists; anything you select (an agent, Claude, a ticket) opens in a sheet over
// the viewport instead (panels/spotlight.tsx).
const RAIL = [
  { value: "board", label: "Board" },
  { value: "waiting", label: "Waiting" },
  { value: "nodes", label: "Nodes" },
] as const;
type RailTab = (typeof RAIL)[number]["value"];

export function ClaudeView() {
  const [demo, setDemo] = useState(false);
  const [feed, setFeed] = useState(createDemo);
  const [view, setView] = useLocalSetting<View>("claude-view", "map");
  const [missionId, setMissionId] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [ticket, setTicket] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    const sync = () => setDemo(new URLSearchParams(window.location.search).get("demo") === "1");
    sync();
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);


  useEffect(() => {
    if (!demo) return;
    const first = setTimeout(() => setFeed((current) => (current.step === 0 ? advanceDemo(current) : current)), 0);
    const timer = setInterval(() => setFeed((current) => advanceDemo(current)), 1100);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [demo]);

  // 1 · 2 · 3 switch the centre view, as on the Board spec (§14.8).
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      if (target instanceof Element && target.closest("input, textarea, select, [contenteditable='true']")) return;
      if (document.querySelector("[data-slot=dialog-popup], [data-spotlight]")) return; // the Spotlight's own 1–7 tab keys win while it is open
      if (event.key === "1") setView("map");
      else if (event.key === "2") setView("board");
      else if (event.key === "3") setView("agents");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setView]);

  const missionsApi = useApi<Mission[]>("/orchestra/missions", { pollMs: 30_000 });
  const liveMissions = useMissions();
  const missions = useMemo(() => {
    const byId = new Map<number, Mission>();
    for (const mission of missionsApi.data ?? []) byId.set(mission.id, mission);
    for (const mission of Object.values(liveMissions)) byId.set(mission.id, { ...byId.get(mission.id), ...mission });
    return [...byId.values()].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  }, [missionsApi.data, liveMissions]);

  // Read #m-3, #m-3/a-forge or #m-3/SAN-12 on first paint and on every hash change, so a reload lands in the same place.
  useEffect(() => {
    const apply = () => {
      const pick = parseHash(window.location.hash);
      if (pick.mission !== null) setMissionId(pick.mission);
      setSelected(pick.agent);
      setTicket(pick.ticket);
    };
    apply();
    window.addEventListener("hashchange", apply);
    return () => window.removeEventListener("hashchange", apply);
  }, []);

  // The open mission was deleted (or a stale #m-… link): fall back to the newest one, or to the empty page.
  useEffect(() => {
    if (demo || missionId === null || missionsApi.data === null || missions.some((mission) => mission.id === missionId)) return;
    const timer = setTimeout(() => {
      setMissionId(missions[0]?.id ?? null);
      setSelected(null);
      setTicket(null);
      if (!missions.length) window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    }, 0);
    return () => clearTimeout(timer);
  }, [demo, missionId, missions, missionsApi.data]);

  // No hash yet: open the first mission once the list arrives.
  useEffect(() => {
    if (demo || missionId !== null || missions.length === 0) return;
    const fromHash = parseHash(window.location.hash).mission;
    const pick = missions.find((mission) => mission.id === fromHash) ?? missions[0]!;
    const timer = setTimeout(() => setMissionId(pick.id), 0);
    return () => clearTimeout(timer);
  }, [demo, missionId, missions]);

  // Keep the address in step with what is open; replaceState does not fire hashchange, so this cannot loop.
  useEffect(() => {
    if (demo || missionId === null) return;
    const part = ticket ? `/${ticket}` : selected && selected !== "claude" ? `/a-${selected}` : "";
    const hash = `#m-${missionId}${part}`;
    if (window.location.hash === hash) return;
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${hash}`);
  }, [demo, missionId, selected, ticket]);

  // The open mission, live: snapshot + frames. An open sheet's own details refetch on `liveRevision` (structural
  // changes only: a status, a ticket, the team, a note), never on a tool call.
  const live = useMissionLive(demo ? null : missionId);
  const connected = useConnected();
  const liveRevision = useMissionChanged(missionId);
  const detail = missionId !== null && live?.detail?.id === missionId ? live.detail : null;
  const agentsData = live?.agents ?? null;
  const taskIds = useMemo(() => (detail?.tasks ?? []).map((task) => task.id), [detail]);
  const liveTaskIds = useMissionTaskIds(missionId);
  const pulseIds = useMemo(() => [...new Set([...taskIds, ...liveTaskIds])], [taskIds, liveTaskIds]);
  const pulses = useMissionPulses(pulseIds);
  const moves = useMissionMoves(missionId);
  const leadChat = useClaude(detail?.lead.session_id ?? null);
  const subagents = useLeadSubagents(demo ? null : missionId);
  const leadRunning = leadChat ? leadChat.phase !== "end" : Boolean(detail?.lead.running);

  const liveTickets = useTickets();
  const tickets = useMemo(() => {
    const byKey = new Map<string, Ticket>();
    for (const item of detail?.tickets ?? []) byKey.set(item.key, item);
    for (const item of Object.values(liveTickets)) if (item.mission_id === missionId) byKey.set(item.key, item);
    return [...byKey.values()];
  }, [detail, liveTickets, missionId]);

  const uniqueAgents = useMemo(() => new Set((detail?.tasks ?? []).map((task) => task.agent)).size, [detail]);
  const ticketsTotal = tickets.filter((item) => item.state !== "wont_do").length;
  const ticketsDone = detail?.progress.counts.done ?? tickets.filter((item) => item.state === "done").length;
  const pending = (detail?.tasks ?? []).reduce((sum, task) => sum + (task.metrics.approvals_pending ?? 0), 0);
  const costUsd = useMemo(() => {
    if (!detail) return 0;
    let total = detail.lead.cost_usd ?? 0;
    for (const task of detail.tasks) {
      if (task.metrics.cost_usd === null) return null;
      total += task.metrics.cost_usd;
    }
    return total;
  }, [detail]);

  const lead = useMemo<ClaudeLead>(
    () => ({
      sessionId: detail?.lead.session_id ?? 0,
      title: liveMissions[missionId ?? -1]?.title ?? detail?.title ?? missions.find((mission) => mission.id === missionId)?.title,
      status: leadRunning ? "working" : detail?.origin === "terminal" ? "terminal" : "idle",
      running: leadRunning,
      agents: agentsData?.agents.length ?? uniqueAgents,
      ticketsDone,
      ticketsTotal,
      costUsd,
      pending,
    }),
    [detail, leadRunning, liveMissions, missionId, missions, agentsData, uniqueAgents, ticketsDone, ticketsTotal, costUsd, pending],
  );

  const mapped = useMemo(() => {
    if (!agentsData) return null;
    const model = viewportFromAgents(lead, { agents: [], handoffs: agentsData.handoffs }, pulses, moves);
    const tasks = detail?.tasks ?? [];
    return { ...model, agents: agentsData.agents.map((row) => nodeFor(row, lead, tasks)) };
  }, [agentsData, lead, pulses, detail, moves]);

  const data: ViewportData = demo ? demoViewport(feed) : mapped ?? { ...EMPTY, lead, pulses, moves };

  // The nodes the owner put in this mission (live mission events carry them after an Add). The canvas only exists once
  // the Claude node is in: it is the lead every crew agent hangs off.
  const chosenMission = missions.find((mission) => mission.id === missionId) ?? null;
  const missionNodes = chosenMission?.nodes ?? detail?.nodes ?? [];
  const hasClaude = demo || missionNodes.includes("claude");
  const hasDesign = !demo && missionNodes.includes("design");
  const design = useDesign(missionId, hasDesign);
  useDesignPaste(hasDesign && selected === "design", design.upload); // a pasted screenshot lands in the open Design node

  const openTicket = tickets.find((item) => item.key === ticket) ?? null;
  const ticketAgents = useMemo(() => {
    if (!openTicket) return null;
    const worked = new Set((detail?.tasks ?? []).filter((task) => task.ticket_id === openTicket.id).map((task) => task.agent));
    return worked.size > 0 ? worked : null;
  }, [openTicket, detail]);

  const rows = useMemo(() => boardRows(tickets, detail?.tasks ?? [], agentsData?.agents ?? [], live?.board ?? null), [tickets, detail, agentsData, live?.board]);
  const agentRows: AgentDto[] = agentsData?.agents ?? [];
  const chosen = missions.find((mission) => mission.id === missionId) ?? null;
  const running = data.agents.reduce((sum, item) => sum + item.running.length, 0) || (detail?.tasks.filter((task) => ["running", "starting", "waiting"].includes(task.status)).length ?? 0);

  const selectAgent = (id: string | null) => {
    setSelected(id);
    setTicket(null);
  };
  // A ticket opens in the dock beside whatever is selected, so an agent's panels stay while you read its ticket.
  const selectTicket = (key: string) => setTicket(key);

  const [railTab, setRailTab] = useLocalSetting<RailTab>("claude-rail", "board");
  const waiting = live?.waiting ?? null;
  const railBody = () => {
    if (railTab === "nodes") {
      return (
        <NodesPanel
          missionId={demo ? null : missionId}
          nodes={missionNodes}
          onAdded={(kind) => {
            void missionsApi.reload();
            if (kind === "claude") selectAgent(LEAD_ID); // the new node is selected, so its sheet opens at once
            if (kind === "design") selectAgent("design");
          }}
          onSelect={selectAgent}
          selected={selected}
        />
      );
    }
    if (railTab === "waiting") return <WaitingPanel data={waiting} onTicket={selectTicket} />;
    return <CompactBoard onSelect={selectTicket} rows={rows} selected={ticket} />;
  };
  const sheetAgent = selected && selected !== LEAD_ID && selected !== "design" ? selected : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <aside aria-label="Missions" className="flex w-full shrink-0 flex-col border-b bg-card lg:w-60 lg:border-e lg:border-b-0">
        <header className="flex items-center gap-2 border-b px-3 py-2">
          <h2 className="font-medium text-sm">Missions</h2>
          <Button aria-label="New mission" className="ms-auto" disabled={demo} onClick={() => setCreating(true)} size="icon-sm" title="New mission" variant="ghost">
            <PlusIcon className="size-4" />
          </Button>
        </header>
        <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto p-2">
          {demo ? (
            <button
              aria-current="page"
              className="flex flex-col gap-1 rounded-lg border border-brand/50 bg-background px-2.5 py-2 text-start outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => {
                setSelected(null);
                setTicket(null);
              }}
              type="button"
            >
              <span className="flex w-full items-center gap-1.5">
                <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-success" />
                <span className="min-w-0 truncate font-medium text-xs">Add CSV export to reports</span>
              </span>
              <span className="text-[10px] text-muted-foreground">demo · page · {data.lead.ticketsDone}/{data.lead.ticketsTotal} tickets</span>
            </button>
          ) : missions.length === 0 ? (
            <p className="px-1 py-2 text-muted-foreground text-xs">{missionsApi.loading ? "Loading missions…" : "No missions yet. A mission Claude starts will appear here."}</p>
          ) : (
            missions.map((mission) => (
              <MissionRow
                active={mission.id === missionId}
                progress={mission.id === missionId ? detail?.progress.total : undefined}
                key={mission.id}
                mission={mission}
                onSelect={() => {
                  setMissionId(mission.id);
                  setSelected(null);
                  setTicket(null);
                }}
              />
            ))
          )}
          {missionsApi.error && <p className="px-1 py-2 text-[11px] text-destructive-foreground">{missionsApi.error}</p>}
        </div>
        {demo && <p className="border-t px-3 py-2 text-[10px] text-muted-foreground">?demo=1 — a fake feed for development only</p>}
      </aside>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="flex h-11 shrink-0 flex-wrap items-center gap-2 border-b px-3">
          <h1 className="min-w-0 truncate font-heading font-semibold text-sm">{data.lead.title ?? "Claude"}</h1>
          <span className="hidden items-center gap-2 text-[10px] text-muted-foreground tabular-nums sm:flex">
            <span>{running} running</span>
            <span>🎫 {data.lead.ticketsDone}/{data.lead.ticketsTotal}</span>
            <span>{money(data.lead.costUsd)}</span>
            {chosen?.origin === "terminal" && <span className="rounded border px-1 py-0.5 text-[9px]">terminal</span>}
          </span>
          <span className="ms-auto">
            <SegmentedControl aria-label="Mission view" onValueChange={setView} options={VIEWS} size="sm" value={view} />
          </span>
        </header>

        {!demo && missionId !== null && live && (!connected || (live.stale && !live.loading)) && (
          <p className="shrink-0 border-b bg-muted/40 px-3 py-1.5 text-[11px] text-muted-foreground" role="status">
            {connected ? "Could not read this mission; trying again…" : "Reconnecting… the mission catches up as soon as the stream is back."}
          </p>
        )}

        <div className="relative h-[58dvh] min-h-0 overflow-hidden lg:h-auto lg:flex-1" data-panel-cell="chat">
          {view === "board" ? (
            <Board loading={!live?.ready} onSelect={selectTicket} rows={rows} selected={ticket} />
          ) : view === "agents" ? (
            <AgentsTable agents={agentRows} loading={!live?.ready} onSelect={selectAgent} selected={selected} />
          ) : !hasClaude ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
              <span className="flex size-10 items-center justify-center rounded-xl border border-dashed text-muted-foreground">
                <ShapesIcon className="size-5" />
              </span>
              <p className="max-w-72 text-muted-foreground text-xs">
                {missionId === null
                  ? "No mission open. Create one with + in the Missions list."
                  : "This mission has no nodes yet. Add Claude from the Nodes panel; selecting it opens the Claude panel."}
              </p>
              {missionId === null && (
                <Button onClick={() => setCreating(true)} size="sm" variant="outline">
                  <PlusIcon className="size-3.5" /> New mission
                </Button>
              )}
            </div>
          ) : (
            <Canvas
              data={data}
              demo={demo}
              design={hasDesign ? { data: design.node, onConnect: (on) => void design.connect(on), onFiles: (files) => void design.upload(files) } : null}
              highlight={ticketAgents}
              onSelect={selectAgent}
              onTicket={selectTicket}
              selected={selected}
              subagents={subagents}
              ticket={ticket}
            />
          )}
          {missionId !== null && !demo && ticket ? (
            <TicketSheet key={ticket} live={liveRevision} onAgent={(agent) => { setTicket(null); selectAgent(agent); }} onClose={() => setTicket(null)} ticketKey={ticket} />
          ) : missionId !== null && !demo && selected === LEAD_ID && hasClaude ? (
            <ClaudeSheet
              missionId={missionId}
              onAgent={selectAgent}
              onClose={() => setSelected(null)}
              onTicket={selectTicket}
              running={leadRunning}
              waiting={waiting ?? null}
            />
          ) : missionId !== null && hasDesign && selected === "design" ? (
            <DesignSheet design={design} onClose={() => setSelected(null)} />
          ) : missionId !== null && !demo && sheetAgent ? (
            <AgentSheet
              agent={sheetAgent}
              leadSession={detail?.lead.session_id ?? null}
              live={liveRevision}
              missionId={missionId}
              onClose={() => setSelected(null)}
              onTicket={selectTicket}
              tasks={detail?.tasks ?? []}
              tickets={tickets}
            />
          ) : null}
        </div>
      </div>

      <aside aria-label="Mission" className="flex w-full shrink-0 flex-col border-t bg-card lg:w-80 lg:border-s lg:border-t-0">
        <nav aria-label="Mission lists" className="flex h-11 shrink-0 items-center gap-0.5 border-b px-2" role="tablist">
          {RAIL.map((item) => {
            const n = item.value === "board" ? rows.length : item.value === "waiting" ? (waiting?.count ?? 0) : missionNodes.length;
            return (
              <button
                aria-selected={railTab === item.value}
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring",
                  railTab === item.value ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
                )}
                key={item.value}
                onClick={() => setRailTab(item.value)}
                role="tab"
                type="button"
              >
                {item.value === "board" ? <KanbanIcon className="size-3.5" /> : item.value === "waiting" ? <BellIcon className="size-3.5" /> : <ShapesIcon className="size-3.5" />}
                {item.label}
                {n > 0 && (
                  <span className={cn("rounded-full px-1.5 text-[10px] tabular-nums", item.value === "waiting" ? "bg-warning/15 text-warning-foreground" : "bg-muted")}>{n}</span>
                )}
              </button>
            );
          })}
        </nav>
        <div className="flex min-h-72 flex-1 flex-col overflow-hidden lg:min-h-0" role="tabpanel">
          {railBody()}
        </div>
      </aside>
      <NewMissionDialog
        onClose={() => setCreating(false)}
        onCreated={async (mission) => {
          // Refresh the list first: the "open mission was deleted" fallback must already see the new one.
          await missionsApi.reload();
          setCreating(false);
          setMissionId(mission.id);
          setSelected(null);
          setTicket(null);
        }}
        open={creating}
      />
    </div>
  );
}
