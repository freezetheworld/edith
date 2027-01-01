"use client";

// The goal a chat is working towards: its state, the plan's steps, and Pause / Resume / Clear. Confetti when it is done.

import { CheckIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Burst } from "@/components/animated-text";
import { StatusBadge } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { type AgentSession, GOAL_STATE } from "@/lib/agent";
import { cn } from "@/lib/utils";

export function GoalBanner({ session, running, onSend }: { session: AgentSession; running: boolean; onSend: (text: string) => void }) {
  const [burst, setBurst] = useState(false);
  const lastGoal = useRef<string | undefined>(undefined);
  // When a goal flips to done, throw a little confetti from the banner.
  const goalState = session.goal_state;
  useEffect(() => {
    const previous = lastGoal.current;
    lastGoal.current = goalState;
    if (previous === "active" && goalState === "done") {
      const t = setTimeout(() => setBurst(true), 0);
      return () => clearTimeout(t);
    }
  }, [goalState]);

  if (!session.goal || !session.goal_state) return null;
  const done = session.plan.filter((p) => p.done).length;
  return (
    <div className="relative mx-3 mb-1 flex flex-col gap-2 rounded-xl bg-muted/50 px-3 py-2.5">
      {burst && <Burst onDone={() => setBurst(false)} />}
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          <StatusBadge label={GOAL_STATE[session.goal_state]!.label} live={session.goal_state === "active" && running} size="sm" tone={GOAL_STATE[session.goal_state]!.tone} />
          {session.plan.length > 0 && <span className="text-muted-foreground text-xs tabular-nums">{done}/{session.plan.length} steps</span>}
          {session.goal_state !== "done" && session.goal_max_cycles > 0 && (
            <span className="text-muted-foreground text-xs tabular-nums" title="Each cycle is one full turn of work. The agent pauses at the limit so a goal can never run away.">
              cycle {Math.min(session.goal_cycles + 1, session.goal_max_cycles)} of {session.goal_max_cycles}
            </span>
          )}
        </span>
        <span className="flex gap-1">
          {session.goal_state === "active" && <Button onClick={() => onSend("/goal pause")} size="xs" variant="ghost">Pause</Button>}
          {(session.goal_state === "paused" || session.goal_state === "blocked") && <Button disabled={running} onClick={() => onSend("/goal resume")} size="xs" variant="ghost">Resume</Button>}
          <Button onClick={() => onSend("/goal clear")} size="xs" variant="ghost">Clear</Button>
        </span>
      </div>
      <p className="line-clamp-2 text-sm">{session.goal}</p>
      <div aria-hidden="true" className="h-0.5 overflow-hidden rounded-full bg-foreground/10">
        <div className="h-full bg-brand motion-safe:transition-[width] motion-safe:duration-500" style={{ width: `${session.plan.length ? (done / session.plan.length) * 100 : session.goal_state === "done" ? 100 : (session.goal_cycles / Math.max(session.goal_max_cycles, 1)) * 100}%` }} />
      </div>
      {session.plan.length > 0 && (
        <ul className="flex flex-col gap-0.5 text-xs">
          {session.plan.map((step, i) => (
            <li className="flex items-start gap-2" key={i}>
              <span aria-hidden="true" className={cn("mt-0.5 flex size-3.5 shrink-0 items-center justify-center rounded-full border", step.done && "border-success bg-success/20")}>{step.done && <CheckIcon className="anim-pop size-2.5" />}</span>
              <span className={cn(step.done && "text-muted-foreground line-through")}>{step.text}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
