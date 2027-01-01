"use client";

// Claude at the centre-left of the canvas: a large orb ringed by the mission's ticket progress, its state, and the
// mission's headline numbers.

import { CoinsIcon, UsersIcon } from "lucide-react";
import { formatUsd } from "@/lib/monitor";
import { cn } from "@/lib/utils";
import type { LayoutNode } from "./fan.ts";
import { Orb, type OrbStatus } from "@/components/orb";
import "./nodes.css";
import type { ClaudeLead } from "./types.ts";

type Props = {
  lead: ClaudeLead;
  node: LayoutNode;
  selected: boolean;
  motion: boolean;
  onSelect: () => void;
};

export function leadStatus(lead: ClaudeLead): OrbStatus {
  if ((lead.pending ?? 0) > 0) return "waiting";
  if (lead.running) return lead.status === "planning" ? "thinking" : "running";
  if (lead.ticketsTotal > 0 && lead.ticketsDone >= lead.ticketsTotal) return "done";
  return "idle";
}

const LEAD_TEXT: Record<OrbStatus, string> = {
  running: "working",
  thinking: "planning",
  waiting: "needs you",
  stalled: "stalled",
  failed: "failed",
  done: "mission done",
  idle: "idle",
};

const ORB = 76;
const RING = 104;

export function LeadNode({ lead, node, selected, motion, onSelect }: Props) {
  const status = leadStatus(lead);
  const label = lead.status === "terminal" && status === "idle" ? "in the terminal" : LEAD_TEXT[status];
  const cost = lead.costUsd === null ? "—" : formatUsd(lead.costUsd);
  const share = lead.ticketsTotal > 0 ? lead.ticketsDone / lead.ticketsTotal : 0;
  const r = RING / 2 - 3;
  const length = 2 * Math.PI * r;

  return (
    <div className="absolute" data-node="claude" style={{ left: node.x, top: node.y, width: node.w, height: node.h, zIndex: selected ? 3 : 2 }}>
      <button
        aria-label={`Claude, ${label}. ${lead.agents} agents, ${lead.ticketsDone} of ${lead.ticketsTotal} tickets done.`}
        aria-pressed={selected}
        className={cn(
          "node-card node-lead group relative flex h-full w-full flex-col items-center rounded-[24px] border px-4 pt-4 pb-3 text-center outline-none",
          "transition-[border-color,box-shadow,translate] duration-300 ease-[var(--motion-ease)]",
          "hover:-translate-y-1 focus-visible:ring-2 focus-visible:ring-ring",
          lead.running && motion && "node-live",
          status === "waiting" && "node-waiting",
          selected && "node-selected",
        )}
        onClick={(event) => {
          event.stopPropagation();
          onSelect();
        }}
        onPointerDown={(event) => event.stopPropagation()}
        style={{ "--node-c1": "#1b5dff", "--node-c2": "#02defc" } as React.CSSProperties}
        type="button"
      >
        <span aria-hidden="true" className="node-tint pointer-events-none absolute inset-x-0 top-0 h-28 rounded-t-[24px]" />
        <span className="relative flex items-center justify-center" style={{ width: RING, height: RING }}>
          <svg aria-hidden="true" className="absolute inset-0 -rotate-90" height={RING} width={RING}>
            <circle cx={RING / 2} cy={RING / 2} fill="none" r={r} stroke="currentColor" strokeOpacity={0.08} strokeWidth={2} />
            <circle
              className="transition-[stroke-dashoffset] duration-700 ease-out"
              cx={RING / 2}
              cy={RING / 2}
              fill="none"
              r={r}
              stroke="url(#lead-ring)"
              strokeDasharray={length}
              strokeDashoffset={length * (1 - share)}
              strokeLinecap="round"
              strokeWidth={2.5}
            />
            <defs>
              <linearGradient id="lead-ring" x1="0" x2="1" y1="0" y2="1">
                <stop offset="0" stopColor="#02defc" />
                <stop offset="1" stopColor="#22c55e" />
              </linearGradient>
            </defs>
          </svg>
          <Orb id="claude" size={ORB} status={status} />
        </span>

        <span className="relative mt-2.5 font-heading font-semibold text-lg leading-none tracking-tight">Claude</span>
        <span className={cn("mt-1.5 flex items-center gap-1.5 text-xs", status === "waiting" ? "text-warning-foreground" : lead.running ? "text-info-foreground" : "text-muted-foreground")}>
          {lead.running && (
            <span className="relative flex size-1.5">
              <span className="live-ping absolute inset-0 rounded-full bg-current" />
              <span className="relative size-1.5 rounded-full bg-current" />
            </span>
          )}
          {status === "waiting" ? `${lead.pending} waiting on you` : label}
        </span>

        <span className="relative mt-auto grid w-full grid-cols-3 border-t border-[var(--node-line)] pt-2.5 text-[11px] text-muted-foreground tabular-nums">
          <span className="flex flex-col items-center gap-0.5" title="Tickets done">
            <span className="font-medium text-[13px] text-foreground">
              {lead.ticketsDone}
              <span className="text-muted-foreground">/{lead.ticketsTotal}</span>
            </span>
            tickets
          </span>
          <span className="flex flex-col items-center gap-0.5 border-x border-[var(--node-line)]" title="Crew members in this mission">
            <span className="flex items-center gap-1 font-medium text-[13px] text-foreground">
              <UsersIcon className="size-3 text-muted-foreground" />
              {lead.agents}
            </span>
            agents
          </span>
          <span className="flex flex-col items-center gap-0.5" title="Claude's turns plus every EDITH attempt">
            <span className="flex items-center gap-1 font-medium text-[13px] text-foreground">
              <CoinsIcon className="size-3 text-muted-foreground" />
              {cost}
            </span>
            spent
          </span>
        </span>
      </button>
    </div>
  );
}
