"use client";

// Sits just above the message box. While the agent works it shows how much of this turn's step limit is used; when a turn
// ended because the budget ran out (the agent wrote a handoff instead of finishing) it says so and offers to continue.

import { HourglassIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { StepMeter } from "@/lib/budget";
import { cn } from "@/lib/utils";

type Props = { meter: StepMeter | null; running: boolean; stopped: boolean; sending: boolean; onContinue: () => void };

export function BudgetStrip({ meter, running, stopped, sending, onContinue }: Props) {
  if (stopped && !running) {
    return (
      <div className="anim-pop mb-2 flex items-center gap-2 rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-sm" role="status">
        <HourglassIcon aria-hidden="true" className="size-4 shrink-0 text-warning" />
        <span className="min-w-0 flex-1">It reached a limit (its steps, or a token ceiling: see the notice above), so it wrote a handoff instead of finishing.</span>
        <Button disabled={sending} onClick={onContinue} size="xs" variant="secondary">
          Continue
        </Button>
      </div>
    );
  }
  if (!running || !meter) return null;
  return (
    <div className="mb-2 flex items-center gap-2 px-1 text-muted-foreground text-xs" title="Steps this turn: each round of tool calls. The agent is warned at 75% and the turn ends with a handoff when they run out.">
      <span className={cn("tabular-nums", meter.tone !== "ok" && "text-warning")}>
        {meter.used} of {meter.max} steps{meter.extended ? " (extended)" : ""}
      </span>
      <span aria-hidden="true" className="h-0.5 flex-1 overflow-hidden rounded-full bg-foreground/10">
        <span className={cn("block h-full motion-safe:transition-[width] motion-safe:duration-500", meter.tone === "ok" ? "bg-brand" : "bg-warning")} style={{ width: `${meter.pct}%` }} />
      </span>
    </div>
  );
}
