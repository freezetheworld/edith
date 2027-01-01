"use client";

// Spotlight sheets: whatever you select on /claude opens in one side sheet over the right of the viewport, with the Map
// still visible on its left. A crew agent → Overview, Live, Tools, Changes, Terminal, Cost; Claude (the lead) → Chat,
// Team, Waiting; a ticket → its inspector (ticket-panel.tsx). One sheet at a time; keys 1–9 switch tabs, Esc closes.
// The bodies are the same ones the dock used (agent-panels.tsx reuses the /agent page's Tools, Changes and Terminal).

import { BellIcon, CoinsIcon, FileDiffIcon, GaugeIcon, ListChecksIcon, MessageSquareIcon, SquareTerminalIcon, UsersIcon, WrenchIcon, XIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ClaudeMark } from "@/components/icons/claude-mark";
import { StatusBadge } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { useMissionLive } from "@/components/agent-events";
import { useApi } from "@/hooks/use-api";
import type { TerminalRun } from "@/lib/agent";
import { formatCompact, formatUsd } from "@/lib/monitor";
import type { AgentDetail, AgentTask, Ticket, Waiting } from "@/lib/orchestra";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";
import { ChangesPanel, CostPanel, LivePanel, OverviewPanel, TerminalPanel, ToolsPanel, useAgentScope } from "./agent-panels";
import { LeadPanel } from "./lead-panel";
import { WaitingPanel } from "./waiting-panel";
import { Orb } from "@/components/orb";

export type SheetTab<T extends string> = { id: T; label: string; icon: React.ReactNode; count?: number; live?: boolean };

/** The sheet frame every selection uses: header, tab strip, close, Esc and number keys. Mount it inside the relative
 * viewport area. */
export function Sheet<T extends string>({
  label,
  header,
  tabs,
  tab,
  onTab,
  onClose,
  children,
}: {
  label: string;
  header: React.ReactNode;
  tabs: SheetTab<T>[];
  tab: T;
  onTab: (tab: T) => void;
  onClose: () => void;
  children: React.ReactNode;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented) return;
      if (document.querySelector("[data-slot=dialog-popup]")) return; // a real dialog on top owns the keys
      if (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true'], .xterm")) return;
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      const pick = tabs[Number(event.key) - 1];
      if (pick) {
        event.preventDefault();
        onTab(pick.id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  return (
    <aside aria-label={label} className="spotlight-sheet absolute inset-y-0 end-0 z-20 flex w-[min(52rem,calc(100%-3rem))] flex-col border-s bg-card shadow-2xl" data-spotlight="">
      <style>{`
        @keyframes spotlight-in { from { transform: translateX(2rem); opacity: 0; } }
        .spotlight-sheet { animation: spotlight-in 220ms var(--motion-ease); }
        html[data-motion-level="off"] .spotlight-sheet { animation: none; }
        @media (prefers-reduced-motion: reduce) { .spotlight-sheet { animation: none; } }
      `}</style>
      <header className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b px-4 py-3 pe-12">{header}</header>
      <nav aria-label={`${label} tabs`} className="flex shrink-0 gap-0.5 overflow-x-auto border-b px-2" role="tablist">
        {tabs.map((t, index) => (
          <button
            aria-selected={tab === t.id}
            className={cn(
              "-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-2 text-xs outline-none motion-control focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              tab === t.id ? "border-brand font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            key={t.id}
            onClick={() => onTab(t.id)}
            role="tab"
            title={`${t.label} (${index + 1})`}
            type="button"
          >
            {t.icon}
            <span>{t.label}</span>
            {t.count !== undefined && <span className="rounded-full bg-muted px-1.5 text-[10px] tabular-nums">{t.count}</span>}
            {t.live && <span aria-hidden="true" className="size-1.5 rounded-full bg-info motion-safe:animate-pulse" />}
          </button>
        ))}
      </nav>
      <Button aria-label="Close (Esc)" className="absolute end-2 top-2.5" onClick={onClose} size="icon-sm" title="Close (Esc)" variant="ghost">
        <XIcon />
      </Button>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden" role="tabpanel">
        {children}
      </div>
    </aside>
  );
}

// --- a crew agent ---------------------------------------------------------------------------------------------------

type AgentTab = "overview" | "live" | "tools" | "changes" | "terminal" | "cost";
const NO_RUNS: TerminalRun[] = [];
const STATUS_TONE: Record<string, Tone> = { running: "info", waiting: "warning", stalled: "danger", idle: "neutral" };

type AgentProps = {
  missionId: number;
  agent: string;
  leadSession: number | null;
  tasks: AgentTask[];
  tickets: Ticket[];
  live: number;
  onClose: () => void;
  onTicket: (key: string) => void;
};

export function AgentSheet(props: AgentProps) {
  return <AgentBody key={props.agent} {...props} />;
}

function AgentBody({ missionId, agent, leadSession, tasks, tickets, live, onClose, onTicket }: AgentProps) {
  const detailApi = useApi<AgentDetail>(`/orchestra/missions/${missionId}/agents/${encodeURIComponent(agent)}`, { live });
  const detail = detailApi.data?.agent === agent ? detailApi.data : null;
  const mine = useMemo(() => tasks.filter((task) => task.agent === agent), [tasks, agent]);
  const scope = useAgentScope(leadSession, mine, tickets, detail?.terminal ?? NO_RUNS);
  const [tab, setTab] = useState<AgentTab>("overview");

  // A running agent opens on Live; one that is idle opens on its Overview.
  const [chose, setChose] = useState(false);
  if (!chose && detail) {
    setChose(true);
    if (detail.live.length > 0) setTab("live");
  }

  const tabs: SheetTab<AgentTab>[] = [
    { id: "overview", label: "Overview", icon: <GaugeIcon className="size-3.5" /> },
    { id: "live", label: "Live", icon: <ListChecksIcon className="size-3.5" />, count: detail?.live.length || undefined, live: (detail?.live.length ?? 0) > 0 },
    { id: "tools", label: "Tools", icon: <WrenchIcon className="size-3.5" />, count: detail?.tools.timeline.length || undefined },
    { id: "changes", label: "Changes", icon: <FileDiffIcon className="size-3.5" />, count: scope.changes.length || undefined },
    { id: "terminal", label: "Terminal", icon: <SquareTerminalIcon className="size-3.5" />, count: scope.runs.length || undefined },
    { id: "cost", label: "Cost", icon: <CoinsIcon className="size-3.5" /> },
  ];

  const o = detail?.overview;
  const name = o?.label || agent;

  const body = () => {
    if (tab === "tools") return <ToolsPanel scope={scope} />;
    if (tab === "changes") return <ChangesPanel scope={scope} />;
    if (tab === "terminal") return <TerminalPanel scope={scope} />;
    if (detailApi.error) return <p className="px-4 py-3 text-destructive-foreground text-xs">{detailApi.error}</p>;
    if (!detail) return <p className="px-4 py-3 text-muted-foreground text-xs">Loading {agent}…</p>;
    if (tab === "live") return <LivePanel detail={detail} onTicket={onTicket} />;
    if (tab === "cost") return <CostPanel detail={detail} />;
    return <OverviewPanel detail={detail} onTicket={onTicket} />;
  };

  return (
    <Sheet
      header={
        <>
          <Orb id={agent} size={28} status={o?.status === "running" ? "running" : "idle"} />
          <span className="flex min-w-0 flex-col">
            <h2 className="font-heading font-semibold text-base leading-tight">{name}</h2>
            <span className="truncate text-[11px] text-muted-foreground">{o?.role ?? ""}</span>
          </span>
          {o && <StatusBadge dot label={o.status} live={o.status === "running"} size="sm" tone={STATUS_TONE[o.status] ?? "neutral"} />}
          {o && (
            <span className="ms-auto flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground tabular-nums">
              {o.models.map((model) => (
                <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.68rem] text-foreground" key={model} title={model}>
                  {model.split(" · ")[0]}
                </code>
              ))}
              <span>🎫 {o.totals.tickets.total} · ✓{o.totals.tickets.done}</span>
              <span>{formatCompact(o.totals.tokens.prompt + o.totals.tokens.completion)} tok</span>
              <span className="text-foreground">{o.totals.cost_usd === null ? "no price" : formatUsd(o.totals.cost_usd)}</span>
            </span>
          )}
        </>
      }
      label={`${name} spotlight`}
      onClose={onClose}
      onTab={setTab}
      tab={tab}
      tabs={tabs}
    >
      {body()}
    </Sheet>
  );
}

// --- Claude, the lead -----------------------------------------------------------------------------------------------

type ClaudeTab = "chat" | "team" | "waiting";


/** The team, live from the mission's frames (a member's state, ticket and last tool change without a refetch). */
function TeamList({ missionId, onAgent, onTicket }: { missionId: number; onAgent: (agent: string) => void; onTicket: (key: string) => void }) {
  const live = useMissionLive(missionId);
  const team = { data: live?.ready ? live.team : null };
  if (!team.data) return <p className="px-4 py-3 text-muted-foreground text-xs">Loading the team…</p>;
  if (!team.data.length) return <p className="px-6 py-8 text-center text-muted-foreground text-xs">No team yet. Claude spawns one after it plans the mission.</p>;
  return (
    <ul className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto p-3">
      {team.data.map((m) => (
        <li key={m.name}>
          <div className="flex flex-col gap-1 rounded-lg border px-3 py-2 text-xs">
            <span className="flex items-center gap-2">
              <Orb id={m.name} size={14} still />
              <button className="font-medium hover:underline" onClick={() => onAgent(m.name)} type="button">{m.name}</button>
              <span className="text-[10px] text-muted-foreground">{m.agent}</span>
              <StatusBadge className="ms-auto" dot label={m.state} live={m.state === "working"} size="sm" tone={m.state === "working" ? "info" : "neutral"} />
            </span>
            {m.current ? (
              <span className="flex min-w-0 items-center gap-2 text-[11px] text-muted-foreground">
                <button className="font-mono text-foreground hover:underline" onClick={() => onTicket(m.current!.ticket_key)} type="button">{m.current.ticket_key}</button>
                <span>{m.current.role}</span>
                <span className="tabular-nums">{m.current.minutes} min</span>
                <span className="min-w-0 truncate">▸ {m.current.last_tool}</span>
              </span>
            ) : m.last ? (
              <span className="truncate text-[11px] text-muted-foreground">
                last: <button className="font-mono hover:underline" onClick={() => onTicket(m.last!.ticket_key)} type="button">{m.last.ticket_key}</button> {m.last.role} {m.last.status}
              </span>
            ) : (
              <span className="text-[11px] text-muted-foreground">waiting for its first ticket</span>
            )}
            <span className="text-[10px] text-muted-foreground tabular-nums">{m.tasks_done} done of {m.tasks} tasks</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function ClaudeSheet({
  missionId,
  running,
  waiting,
  onClose,
  onAgent,
  onTicket,
}: {
  missionId: number;
  running: boolean;
  waiting: Waiting | null;
  onClose: () => void;
  onAgent: (agent: string) => void;
  onTicket: (key: string) => void;
}) {
  const [tab, setTab] = useState<ClaudeTab>("chat");
  const tabs: SheetTab<ClaudeTab>[] = [
    { id: "chat", label: "Chat", icon: <MessageSquareIcon className="size-3.5" />, live: running },
    { id: "team", label: "Team", icon: <UsersIcon className="size-3.5" /> },
    { id: "waiting", label: "Waiting on you", icon: <BellIcon className="size-3.5" />, count: waiting?.count || undefined },
  ];
  return (
    <Sheet
      header={
        <>
          <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-brand-soft text-brand">
            <ClaudeMark className="size-4.5" />
          </span>
          <span className="flex min-w-0 flex-col">
            <h2 className="font-heading font-semibold text-base leading-tight">Claude</h2>
            <span className="text-[11px] text-muted-foreground">the lead: plans, staffs the team, hands out tickets, verifies</span>
          </span>
          <StatusBadge dot label={running ? "working" : "idle"} live={running} size="sm" tone={running ? "info" : "neutral"} />
        </>
      }
      label="Claude spotlight"
      onClose={onClose}
      onTab={setTab}
      tab={tab}
      tabs={tabs}
    >
      {tab === "chat" ? (
        <LeadPanel missionId={missionId} />
      ) : tab === "team" ? (
        <TeamList missionId={missionId} onAgent={onAgent} onTicket={onTicket} />
      ) : (
        <WaitingPanel data={waiting} onTicket={onTicket} />
      )}
    </Sheet>
  );
}
