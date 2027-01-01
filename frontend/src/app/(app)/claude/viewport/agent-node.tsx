"use client";

// One crew member Claude used in this mission (§15.1). One node however many tickets it takes. A vertical card: the orb
// sits centred on top as the agent's state at a glance: its colours are the agent's own, and how it
// moves follows what the agent is doing. The card only reads props: the canvas owns the rAF loop and passes `now`.

import { CheckIcon, CpuIcon, XIcon } from "lucide-react";
import { memo, useState } from "react";
import { formatCompact, formatUsd } from "@/lib/monitor";
import { cn } from "@/lib/utils";
import type { LayoutNode } from "./fan.ts";
import { Orb, orbPalette, type OrbStatus } from "@/components/orb";
import "./nodes.css";
import type { AgentNodeData } from "./types.ts";

const TWEEN_MS = 400;
const easeOut = (t: number) => 1 - (1 - t) ** 3;

/** Numbers count up instead of jumping. With motion off, or before the canvas's first frame, the real value is shown. */
function useTween(target: number, now: number, motion: boolean): number {
  const [tween, setTween] = useState({ target, from: target, at: 0 });
  const t = motion ? Math.min(1, Math.max(0, (now - tween.at) / TWEEN_MS)) : 1;
  const shown = tween.from + (tween.target - tween.from) * easeOut(t);
  if (tween.target !== target) {
    // Adjusting state during render is the documented way to tween from the value on screen: the next render starts at it.
    setTween({ target, from: shown, at: now });
  }
  return shown;
}

/** What the orb and the status line show. Order matters: waiting on the owner beats everything. */
export function agentStatus(agent: AgentNodeData): OrbStatus {
  const { tickets } = agent;
  if (agent.needsYou) return "waiting";
  if (agent.stalled) return "stalled";
  if (agent.running.length > 0) return "running";
  if (tickets.failed > 0 && tickets.done < tickets.total) return "failed";
  if (tickets.total > 0 && tickets.done >= tickets.total) return "done";
  return "idle";
}

export const STATUS_TEXT: Record<OrbStatus, string> = {
  running: "working",
  thinking: "thinking",
  waiting: "needs you",
  stalled: "stalled",
  failed: "failed",
  done: "done",
  idle: "idle",
};

export const STATUS_CLASS: Record<OrbStatus, string> = {
  running: "text-info-foreground",
  thinking: "text-info-foreground",
  waiting: "text-warning-foreground",
  stalled: "text-muted-foreground",
  failed: "text-destructive-foreground",
  done: "text-success-foreground",
  idle: "text-muted-foreground",
};

/** "the Builder: writes the code…" or "Builder, who writes the code…" → "Builder". The full sentence stays in the tooltip. */
export function shortRole(role: string): string {
  return role.split(/[:,;(]| [—–-] | who | that /)[0]!.replace(/^the\s+/i, "").trim() || role;
}

function Segments({ progress }: { progress: { work: number; verified: number; reviewed: number } }) {
  const parts = [
    { key: "work", value: Math.max(0, Math.min(50, progress.work)), className: "bg-brand" },
    { key: "verified", value: Math.max(0, Math.min(35, progress.verified)), className: "bg-success" },
    { key: "reviewed", value: Math.max(0, Math.min(15, progress.reviewed)), className: "bg-foreground/60" },
  ];
  return (
    <span aria-hidden="true" className="flex h-1 min-w-0 flex-1 gap-px overflow-hidden rounded-full bg-foreground/[0.07]">
      {parts.map((part) => (
        <span className={cn("h-full transition-[width] duration-500 ease-out", part.className)} key={part.key} style={{ width: `${part.value}%` }} />
      ))}
    </span>
  );
}

type Props = {
  agent: AgentNodeData;
  node: LayoutNode;
  lead: LayoutNode;
  selected: boolean;
  /** The open ticket was worked on by this agent. */
  highlighted?: boolean;
  /** Another ticket is open and this agent did not work on it. */
  dimmed?: boolean;
  motion: boolean;
  now: number;
  /** The latest tool call for this agent: its time flashes the orb, its outcome picks the colour. */
  pulse: { at: number; ok: boolean } | null;
  onSelect: () => void;
};

const sameBox = (a: LayoutNode, b: LayoutNode) => a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

/** A card re-renders only when its own agent, place, selection or flash changed (the page keeps unchanged agents as the
 * same objects), or while the canvas clock runs a tween. One agent's frame redraws one card, not the whole crew. */
export const AgentNode = memo(AgentCard, (a, b) =>
  a.agent === b.agent &&
  sameBox(a.node, b.node) &&
  sameBox(a.lead, b.lead) &&
  a.selected === b.selected &&
  a.highlighted === b.highlighted &&
  a.dimmed === b.dimmed &&
  a.motion === b.motion &&
  a.now === b.now &&
  a.pulse?.at === b.pulse?.at &&
  a.pulse?.ok === b.pulse?.ok,
);

function AgentCard({ agent, node, lead, selected, highlighted, dimmed, motion, now, pulse, onSelect }: Props) {
  const tokens = agent.tokens.prompt + agent.tokens.completion;
  const shownTokens = useTween(tokens, now, motion);
  const shownCost = useTween(agent.costUsd ?? 0, now, motion);
  const status = agentStatus(agent);
  const running = agent.running.length;
  const [c1, c2] = orbPalette(agent.id);
  const fromLead = {
    x: lead.x + lead.w / 2 - (node.x + node.w / 2),
    y: lead.y + lead.h / 2 - (node.y + node.h / 2),
  };
  const liveTool = agent.running[0]?.lastTool || agent.lastTool || "";
  const statusText = status === "running" && running > 1 ? `${running} running` : STATUS_TEXT[status];
  const attempt = agent.running[0];
  // "deepseek-flash · DeepSeek API" → "deepseek-flash"; the provider stays in the tooltip.
  const models = [...new Set((agent.models ?? []).map((entry) => entry.split(" · ")[0]!.trim()).filter(Boolean))];

  return (
    <div
      className="absolute orchestra-spawn"
      data-node={agent.id}
      style={
        {
          left: node.x,
          top: node.y,
          width: node.w,
          height: node.h,
          "--orchestra-from-x": `${fromLead.x}px`,
          "--orchestra-from-y": `${fromLead.y}px`,
          "--node-c1": c1,
          "--node-c2": c2,
          zIndex: selected ? 3 : running > 0 ? 2 : 1,
        } as React.CSSProperties
      }
    >
      <button
        aria-label={`${agent.label}, ${statusText}. ${agent.tickets.total} tickets.`}
        aria-pressed={selected}
        className={cn(
          "node-card group relative flex h-full w-full flex-col items-center rounded-[20px] border text-center outline-none",
          "transition-[opacity,border-color,box-shadow,translate,filter] duration-300 ease-[var(--motion-ease)]",
          "hover:-translate-y-1 focus-visible:ring-2 focus-visible:ring-ring",
          status === "running" && motion && "node-live",
          status === "waiting" && "node-waiting",
          status === "failed" && "border-destructive/45",
          selected && "node-selected",
          highlighted && "border-brand/60",
          dimmed && "opacity-30 saturate-50",
          agent.stalled && "border-dashed",
        )}
        onClick={(event) => {
          event.stopPropagation();
          onSelect();
        }}
        onPointerDown={(event) => event.stopPropagation()}
        type="button"
      >
        <span aria-hidden="true" className="node-tint pointer-events-none absolute inset-x-0 top-0 h-24 rounded-t-[20px]" />
        <Orb className="relative mt-4" flashKey={pulse?.at} flashTone={pulse && !pulse.ok ? "bad" : "ok"} id={agent.id} size={58} status={status} />

        <span className="relative mt-2.5 max-w-[calc(100%-24px)] truncate font-heading font-semibold text-base leading-none tracking-tight">{agent.label}</span>
        <span className="relative mt-1.5 flex h-4 max-w-[calc(100%-24px)] items-center gap-1.5 whitespace-nowrap text-[11px]">
          <span className="min-w-0 truncate text-muted-foreground" title={agent.role}>{shortRole(agent.role)}</span>
          <span aria-hidden="true" className="size-0.5 shrink-0 rounded-full bg-muted-foreground/60" />
          <span className={cn("flex shrink-0 items-center gap-1 font-medium", STATUS_CLASS[status])}>
            {(status === "running" || status === "waiting") && (
              <span className="relative flex size-1.5">
                {motion && <span className="live-ping absolute inset-0 rounded-full bg-current" />}
                <span className="relative size-1.5 rounded-full bg-current" />
              </span>
            )}
            {statusText}
          </span>
        </span>

        <span className="relative mt-2.5 flex h-[22px] w-[calc(100%-24px)] items-center justify-center rounded-lg bg-foreground/[0.045] px-2 font-mono text-[10.5px] text-muted-foreground">
          {liveTool ? (
            <span className="tool-swap flex min-w-0 items-center" key={liveTool}>
              {running === 0 && <span className="me-1 shrink-0 font-sans text-muted-foreground/60">Last:</span>}
              <span className="truncate">{liveTool}</span>
              {running > 0 && motion && <span aria-hidden="true" className="tool-caret ms-0.5 h-3 w-[5px] shrink-0 bg-current" />}
            </span>
          ) : (
            <span className="text-muted-foreground/60">{running > 0 ? "starting…" : "no tool calls yet"}</span>
          )}
        </span>

        <span className="relative mt-2 flex h-4 w-[calc(100%-24px)] items-center gap-2">
          {attempt ? (
            <>
              <span className="shrink-0 font-mono text-[10px] text-foreground/80 tabular-nums">{attempt.ticketKey}</span>
              <Segments progress={attempt.progress} />
              <span className="shrink-0 text-[10px] text-muted-foreground tabular-nums">{attempt.progress.total}%</span>
            </>
          ) : (
            agent.tickets.total === 0 && <span className="w-full text-[10px] text-muted-foreground/70">No ticket yet</span>
          )}
        </span>

        <span className="relative mt-auto flex w-full items-center gap-2.5 whitespace-nowrap border-t border-[var(--node-line)] px-3 py-2 text-[10.5px] text-muted-foreground tabular-nums">
          <span
            className="flex min-w-0 items-center gap-1 font-mono text-[10px]"
            title={models.length ? (agent.models ?? []).map((entry) => entry.replace(" · ", " via ")).join("\n") : "No model recorded yet"}
          >
            <CpuIcon className="size-3 shrink-0" />
            <span className="min-w-0 truncate">{models[0] ?? "—"}</span>
            {models.length > 1 && <span className="shrink-0 text-muted-foreground/70">+{models.length - 1}</span>}
          </span>
          <span className="ms-auto flex shrink-0 items-center gap-2">
            <span className={cn("flex items-center gap-0.5", agent.tickets.done > 0 && "text-success-foreground")} title={`${agent.tickets.done} of ${agent.tickets.total} tickets done, ${agent.tickets.active} active`}>
              <CheckIcon className="size-3" />
              {agent.tickets.done}/{agent.tickets.total}
            </span>
            {agent.tickets.failed > 0 && (
              <span className="flex items-center gap-0.5 text-destructive-foreground" title="failed or changes requested">
                <XIcon className="size-3" />
                {agent.tickets.failed}
              </span>
            )}
            <span className="text-foreground/80" title={`${Math.round(tokens).toLocaleString()} tokens · ${agent.costUsd === null ? "a model this agent used has no price" : "cost of this agent's attempts"}`}>
              {agent.costUsd === null ? `${formatCompact(shownTokens)} tok` : formatUsd(shownCost)}
            </span>
          </span>
        </span>
      </button>
    </div>
  );
}
