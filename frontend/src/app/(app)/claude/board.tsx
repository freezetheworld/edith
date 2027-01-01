"use client";

// The Board: the §14.8 Kanban of tickets, built from the mission's tickets and attempts. GET /missions/{id}/board is
// folded in when a build returns ticket cards (ticket_key/state); until then the ticket rows carry the same numbers.

import { ChevronDownIcon, ChevronRightIcon } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { formatUsd } from "@/lib/monitor";
import type { AgentDto, AgentTask, BoardCard, Progress, Ticket } from "@/lib/orchestra";
import { cn } from "@/lib/utils";
import { Orb } from "@/components/orb";

export type BoardRow = {
  key: string;
  title: string;
  state: string;
  kind: string;
  size: string;
  points: number;
  progress: Progress;
  agents: string[];
  attempts: number;
  costUsd: number | null;
  needsYou: boolean;
  question: boolean;
  running: boolean;
};

const EMPTY_PROGRESS: Progress = { work: 0, verified: 0, reviewed: 0, total: 0 };
const money = (usd: number | null | undefined) => (usd === null || usd === undefined ? "no price" : formatUsd(usd));

function costOf(tasks: AgentTask[]): number | null {
  if (tasks.length === 0) return 0;
  let total = 0;
  for (const task of tasks) {
    if (task.metrics.cost_usd === null) return null;
    total += task.metrics.cost_usd;
  }
  return total;
}

/** Ticket rows for the board and its compact dock copy. Cards from /board win when they carry a ticket key. */
export function boardRows(tickets: Ticket[], tasks: AgentTask[], agents: AgentDto[], cards?: BoardCard[] | null): BoardRow[] {
  const fromCards = new Map((cards ?? []).filter((card) => card.ticket_key).map((card) => [card.ticket_key!, card]));
  const rows = tickets.map<BoardRow>((ticket) => {
    const mine = tasks.filter((task) => task.ticket_id === ticket.id);
    const card = fromCards.get(ticket.key);
    return {
      key: ticket.key,
      title: ticket.title,
      state: card?.state ?? ticket.state,
      kind: ticket.kind,
      size: ticket.size,
      points: ticket.points,
      progress: card?.progress ?? ticket.progress ?? EMPTY_PROGRESS,
      agents: [...new Set(mine.map((task) => task.agent))],
      attempts: card?.attempts ?? mine.length,
      costUsd: card ? card.cost_usd : costOf(mine),
      needsYou: card?.needs_you ?? mine.some((task) => task.metrics.needs_you || task.status === "waiting"),
      question: mine.some((task) => task.status === "waiting"),
      running: mine.some((task) => ["running", "starting", "waiting"].includes(task.status)),
    };
  });
  // A build whose /board returns ticket cards but no ticket detail is still drawable.
  if (rows.length === 0) {
    for (const card of fromCards.values()) {
      rows.push({
        key: card.ticket_key!,
        title: card.title,
        state: card.state ?? "ready",
        kind: "task",
        size: "M",
        points: 0,
        progress: card.progress ?? EMPTY_PROGRESS,
        agents: [card.agent],
        attempts: card.attempts ?? 1,
        costUsd: card.cost_usd,
        needsYou: Boolean(card.needs_you),
        question: false,
        running: ["running", "starting", "waiting"].includes(card.status),
      });
    }
  }
  return rows;
}

const COLUMNS = [
  { id: "proposed", label: "Proposed", states: ["proposed"] },
  { id: "ready", label: "Ready", states: ["ready"] },
  { id: "progress", label: "In progress", states: ["in_progress"] },
  { id: "blocked", label: "Blocked", states: ["blocked"] },
  { id: "review", label: "Review", states: ["verifying", "in_review", "approved"] },
  { id: "changes", label: "Changes", states: ["changes_requested"] },
  { id: "done", label: "Done", states: ["done"] },
] as const;

const SIDE = [
  { id: "backlog", label: "Backlog", states: ["backlog"] },
  { id: "wont_do", label: "Won't do", states: ["wont_do"] },
] as const;

export function ProgressBar({ progress, className }: { progress: Progress; className?: string }) {
  const parts = [
    { value: Math.max(0, Math.min(50, progress.work)), className: "bg-brand" },
    { value: Math.max(0, Math.min(35, progress.verified)), className: "bg-success" },
    { value: Math.max(0, Math.min(15, progress.reviewed)), className: "bg-foreground/55" },
  ];
  return (
    <span aria-hidden="true" className={cn("flex h-1.5 w-full overflow-hidden rounded-full bg-muted", className)}>
      {parts.map((part, index) => (
        <span className={part.className} key={index} style={{ width: `${part.value}%` }} />
      ))}
    </span>
  );
}

function Chips({ row }: { row: BoardRow }) {
  if (row.state !== "blocked" && !row.question && !row.needsYou) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {row.state === "blocked" && <Badge size="sm" variant="warning">blocked</Badge>}
      {row.question && <Badge size="sm" variant="warning">question</Badge>}
      {row.needsYou && <Badge size="sm" variant="error">needs you</Badge>}
    </span>
  );
}

function BoardCardButton({ row, selected, onSelect }: { row: BoardRow; selected: boolean; onSelect: (key: string) => void }) {
  return (
    <button
      aria-pressed={selected}
      className={cn(
        "flex w-full flex-col gap-1.5 rounded-lg border bg-card p-2 text-start outline-none motion-control",
        "hover:border-border-strong focus-visible:ring-2 focus-visible:ring-ring",
        selected && "border-brand/60 ring-1 ring-brand/40",
      )}
      onClick={() => onSelect(row.key)}
      type="button"
    >
      <span className="flex w-full items-center gap-1">
        <span className="font-mono text-[10px] tabular-nums">{row.key}</span>
        <span className="rounded bg-muted px-1 text-[9px] text-muted-foreground">{row.kind}</span>
        <span className="rounded bg-muted px-1 text-[9px] text-muted-foreground">{row.size}</span>
        {row.running && <span aria-label="an attempt is running" className="ms-auto size-1.5 rounded-full bg-brand" />}
      </span>
      <span className="line-clamp-2 text-xs font-medium leading-snug">{row.title || "Untitled ticket"}</span>
      <ProgressBar progress={row.progress} />
      <span className="flex w-full items-center gap-1 text-[10px] text-muted-foreground tabular-nums">
        <span aria-hidden="true" className="flex items-center gap-0.5">{row.agents.length ? row.agents.map((agent) => <Orb id={agent} key={agent} size={12} still />) : "—"}</span>
        {row.attempts > 0 && <span>×{row.attempts}</span>}
        <span className="ms-auto">{row.attempts > 0 ? money(row.costUsd) : "—"}</span>
      </span>
      <Chips row={row} />
    </button>
  );
}

export function Board({ rows, selected, onSelect, loading }: { rows: BoardRow[]; selected: string | null; onSelect: (key: string) => void; loading?: boolean }) {
  const [side, setSide] = useState(false);
  const columns = side ? [...COLUMNS, ...SIDE] : COLUMNS;
  const inColumn = (states: readonly string[]) => rows.filter((row) => states.includes(row.state));
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-3 py-2">
        <span className="text-[11px] text-muted-foreground">{rows.length} ticket{rows.length === 1 ? "" : "s"}</span>
        <span className="ms-auto flex items-center gap-1">
          <button
            aria-pressed={side}
            className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => setSide((open) => !open)}
            type="button"
          >
            {side ? <ChevronDownIcon className="size-3" /> : <ChevronRightIcon className="size-3" />}
            Backlog &amp; Won&apos;t do
          </button>
        </span>
      </div>
      <div className="flex min-h-0 flex-1 overflow-x-auto">
        {columns.map((column) => {
          const cards = inColumn(column.states);
          return (
            <section className="flex w-56 shrink-0 flex-col border-e last:border-e-0" key={column.id}>
              <header className="flex items-center gap-1.5 border-b px-2.5 py-1.5">
                <h3 className="font-medium text-[11px]">{column.label}</h3>
                <span className="rounded-full bg-muted px-1.5 text-[10px] text-muted-foreground tabular-nums">{cards.length}</span>
              </header>
              <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-2">
                {cards.map((row) => (
                  <BoardCardButton key={row.key} onSelect={onSelect} row={row} selected={selected === row.key} />
                ))}
                {cards.length === 0 && <p className="px-1 py-2 text-[10px] text-muted-foreground">{loading ? "Loading…" : "Nothing here."}</p>}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}

/** The dock's copy: one scrollable list in board order, with the same cards tightened to a row. */
export function CompactBoard({ rows, selected, onSelect }: { rows: BoardRow[]; selected: string | null; onSelect: (key: string) => void }) {
  const order: readonly string[] = [...COLUMNS, ...SIDE].flatMap((column) => column.states);
  const sorted = [...rows].sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state) || a.key.localeCompare(b.key));
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto p-2">
      {sorted.length === 0 && <p className="px-1 py-2 text-[11px] text-muted-foreground">No tickets yet.</p>}
      {sorted.map((row) => (
        <button
          aria-pressed={selected === row.key}
          className={cn(
            "flex flex-col gap-1 rounded-md border px-2 py-1.5 text-start outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring",
            selected === row.key ? "border-brand/60 bg-background" : "border-transparent hover:bg-accent/50",
          )}
          key={row.key}
          onClick={() => onSelect(row.key)}
          type="button"
        >
          <span className="flex w-full items-center gap-1.5 text-[10px]">
            <span className="font-mono tabular-nums">{row.key}</span>
            <span className="truncate text-muted-foreground">{row.state.replaceAll("_", " ")}</span>
            <span className="ms-auto tabular-nums">{row.attempts > 0 ? money(row.costUsd) : "—"}</span>
          </span>
          <span className="line-clamp-1 text-[11px] font-medium">{row.title || "Untitled ticket"}</span>
          <ProgressBar progress={row.progress} />
        </button>
      ))}
    </div>
  );
}
