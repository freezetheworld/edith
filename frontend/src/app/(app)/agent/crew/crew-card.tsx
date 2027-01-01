"use client";

// The crew card: when EDITH delegates, a small card in the chat shows the specialist agents she started, live: who each one is,
// what it was asked, what it is doing right now (or what it concluded), which providers answered, and whether it needs you.
// Click an agent to open its own chat (it is also listed under this chat in the sidebar).

import { CheckIcon, ChevronRightIcon, ShieldQuestionIcon, UsersIcon } from "lucide-react";
import type { CrewMember } from "@/lib/agent";
import { cn } from "@/lib/utils";
import { Orb } from "@/components/orb";

const open = (id: number) => {
  window.location.hash = `#chat-${id}`;
};

function Ring({ member }: { member: CrewMember }) {
  const working = member.status === "running" && !member.needs_you;
  return (
    <span className="relative grid size-9 shrink-0 place-items-center">
      <span className={cn("absolute inset-0 rounded-full border", member.needs_you ? "border-warning/60 motion-safe:animate-pulse" : working ? "border-info/30" : "border-border")} />
      {working && <span aria-hidden="true" className="absolute inset-0 rounded-full border-2 border-transparent border-t-info motion-safe:animate-spin" />}
      <Orb id={member.agent} size={26} status={member.needs_you ? "waiting" : working ? "running" : "idle"} still={!working && !member.needs_you} />
      {member.status === "idle" && member.answer && (
        <span className="anim-pop absolute -end-0.5 -bottom-0.5 grid size-4 place-items-center rounded-full bg-success text-success-foreground">
          <CheckIcon className="size-3" />
        </span>
      )}
    </span>
  );
}

function Member({ member }: { member: CrewMember }) {
  const first = member.answer.split("\n").find((l) => l.trim()) ?? "";
  return (
    <li>
      <button
        className="group flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-start outline-none hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring"
        onClick={() => open(member.id)}
        type="button"
      >
        <Ring member={member} />
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="flex items-baseline gap-2">
            <span className="font-medium text-sm">{member.label.replace(/^\S+\s/, "")}</span>
            <span className="min-w-0 truncate text-muted-foreground text-xs">{member.task}</span>
          </span>
          <span className={cn("truncate text-xs", member.needs_you ? "text-warning-foreground" : member.status === "running" ? "shimmer-text text-muted-foreground" : "text-muted-foreground")}>
            {member.needs_you ? (
              <span className="inline-flex items-center gap-1">
                <ShieldQuestionIcon className="size-3" /> Needs your approval, shown below
              </span>
            ) : member.status === "running" ? (
              member.last_action || "Starting…"
            ) : (
              first || "Finished"
            )}
          </span>
        </span>
        <span className="hidden shrink-0 flex-col items-end text-[0.65rem] text-muted-foreground tabular-nums sm:flex">
          {member.providers.length > 0 && <span className="max-w-28 truncate">{member.providers.join(", ")}</span>}
          <span>
            {member.steps} step{member.steps === 1 ? "" : "s"}
            {member.autonomy === "read_only" ? " · read-only" : member.autonomy === "ask" ? " · asks first" : ""}
          </span>
        </span>
        <ChevronRightIcon className="size-3.5 shrink-0 text-muted-foreground opacity-0 motion-control group-hover:opacity-100" />
      </button>
    </li>
  );
}

export function CrewCard({ members }: { members: CrewMember[] }) {
  if (members.length === 0) return null;
  const working = members.filter((m) => m.status === "running").length;
  return (
    <section aria-label="Crew" className="anim-rise flex flex-col gap-1 rounded-xl border bg-muted/30 p-2">
      <h3 className="flex items-center gap-2 px-2 pt-0.5 text-muted-foreground text-xs">
        <UsersIcon className="size-3.5" />
        <span className="font-medium text-foreground">Crew</span>
        <span>
          {members.length} agent{members.length === 1 ? "" : "s"}
          {working > 0 ? ` · ${working} working` : " · done"}
        </span>
      </h3>
      <ul className="flex flex-col">
        {members.map((m) => (
          <Member key={m.id} member={m} />
        ))}
      </ul>
    </section>
  );
}
