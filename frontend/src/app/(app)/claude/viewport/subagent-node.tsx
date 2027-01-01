"use client";

// One of Claude's OWN sub-agents (its Agent/Task tool, docs/31 §13), not an EDITH crew member: a small chip that sits
// beside the lead node while it runs. The crew fan owns the space right of Claude (fan.ts), so these stack on the left.
// The card only reads props; the canvas owns the clock, the pan/zoom and the spawn keyframes (.orchestra-spawn).

import { WrenchIcon } from "lucide-react";
import { ClaudeMark } from "@/components/icons/claude-mark";
import type { ClaudeSubagent } from "@/lib/claude";
import { cn } from "@/lib/utils";
import type { LayoutNode } from "./fan.ts";

export const SUBAGENT_W = 140;
export const SUBAGENT_H = 44;
const GAP_X = 40; // from the lead's left edge to the first column
const STEP_X = SUBAGENT_W + 16;
const STEP_Y = SUBAGENT_H + 10;
export const SUBAGENTS_PER_COLUMN = 5;

export type SubagentBox = { id: string; x: number; y: number; w: number; h: number };

/**
 * Where each sub-agent goes, in the same coordinates as the board fan.ts laid out. Pure. Columns grow leftwards from the
 * lead, each centred on the lead's middle, so a slot never changes while earlier sub-agents stay in the list. Everything
 * is left of the lead's left edge, and the crew fan only uses x right of the lead's centre, so the two never overlap.
 * `left` is the smallest x used (it can be negative): the canvas widens its board by `PAD - left` when it is below PAD.
 */
export function placeSubagents(lead: LayoutNode, items: readonly Pick<ClaudeSubagent, "id">[]): { boxes: SubagentBox[]; left: number; top: number; bottom: number } {
  const midY = lead.y + lead.h / 2;
  const boxes = items.map((item, index) => {
    const column = Math.floor(index / SUBAGENTS_PER_COLUMN);
    const row = index % SUBAGENTS_PER_COLUMN;
    const inColumn = Math.min(SUBAGENTS_PER_COLUMN, items.length - column * SUBAGENTS_PER_COLUMN);
    const x = lead.x - GAP_X - SUBAGENT_W - column * STEP_X;
    const y = midY - (inColumn * STEP_Y - 10) / 2 + row * STEP_Y;
    return { id: item.id, x, y, w: SUBAGENT_W, h: SUBAGENT_H };
  });
  if (boxes.length === 0) return { boxes, left: lead.x, top: lead.y, bottom: lead.y + lead.h };
  return {
    boxes,
    left: Math.min(...boxes.map((box) => box.x)),
    top: Math.min(lead.y, ...boxes.map((box) => box.y)),
    bottom: Math.max(lead.y + lead.h, ...boxes.map((box) => box.y + box.h)),
  };
}

const STATUS: Record<ClaudeSubagent["status"], { label: string; dot: string }> = {
  running: { label: "running", dot: "bg-brand" },
  done: { label: "done", dot: "bg-success" },
  failed: { label: "failed", dot: "bg-destructive" },
};

type Props = {
  agent: ClaudeSubagent;
  box: SubagentBox;
  lead: LayoutNode;
  /** false under Motion Off / reduced motion: no pulse (the spawn keyframes are switched off by the canvas CSS). */
  motion: boolean;
};

export function SubagentNode({ agent, box, lead, motion }: Props) {
  const status = STATUS[agent.status] ?? STATUS.running;
  const kind = agent.subagent_type || "sub-agent";
  const fromLead = { x: lead.x + lead.w / 2 - (box.x + box.w / 2), y: lead.y + lead.h / 2 - (box.y + box.h / 2) };
  return (
    <div
      aria-label={`Claude's ${kind} sub-agent, ${status.label}: ${agent.description}. ${agent.tools} tool calls.`}
      className={cn("absolute flex items-center gap-1.5 rounded-lg border bg-card px-2 text-start orchestra-spawn", agent.status !== "running" && "opacity-70")}
      data-node={`sub:${agent.id}`}
      role="img"
      style={
        {
          left: box.x,
          top: box.y,
          width: box.w,
          height: box.h,
          "--orchestra-from-x": `${fromLead.x}px`,
          "--orchestra-from-y": `${fromLead.y}px`,
        } as React.CSSProperties
      }
      title={`${kind}${agent.background ? " · background" : ""}\n${agent.description}`}
    >
      {/* The Claude tint comes from the theme Claude's own panel uses, scoped to the mark only. */}
      <span aria-hidden="true" className="claude-theme flex size-6 shrink-0 items-center justify-center rounded-md bg-brand-soft text-brand">
        <ClaudeMark className="size-3.5" />
      </span>
      <span className="flex min-w-0 flex-1 flex-col leading-tight">
        <span className="flex items-center gap-1 text-[10px] font-medium">
          <span className="min-w-0 truncate">{kind}</span>
          <span aria-hidden="true" className={cn("ms-auto size-1.5 shrink-0 rounded-full", status.dot, agent.status === "running" && motion && "animate-pulse")} />
        </span>
        <span className="flex items-center gap-1 text-[9px] text-muted-foreground">
          <span className="min-w-0 flex-1 truncate">{agent.description || "—"}</span>
          <span className="flex shrink-0 items-center gap-0.5 tabular-nums">
            <WrenchIcon aria-hidden="true" className="size-2.5" />
            {agent.tools}
          </span>
        </span>
      </span>
    </div>
  );
}
