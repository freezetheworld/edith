"use client";

import type { Member } from "@/lib/crew-scope";
import { cn } from "@/lib/utils";
import { Orb } from "@/components/orb";

/** One chip per agent (plus Everyone) on a single scrollable line, in that agent's colour; a pulsing ring means it is working now. */
export function AgentFilter({ members, value, onChange, counts, label, total }: { members: Member[]; value: string; onChange: (key: string) => void; counts: Record<string, number>; label: string; total?: number }) {
  total ??= Object.values(counts).reduce((a, b) => a + b, 0); // pass it when agents share items (the same page found twice counts once)
  const chip = (active: boolean) => cn("inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", active ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground");
  return (
    <div aria-label={label} className="flex gap-1 overflow-x-auto border-b px-3 py-2 [scrollbar-width:none]" role="group">
      <button aria-pressed={value === "all"} className={chip(value === "all")} onClick={() => onChange("all")} type="button">
        Everyone <span className="tabular-nums">{total}</span>
      </button>
      {members.map((m) => (
        <button aria-pressed={value === m.key} className={chip(value === m.key)} key={m.key} onClick={() => onChange(value === m.key ? "all" : m.key)} type="button">
          <span aria-hidden="true" className="relative flex size-2">
            {m.running && <span className={cn("absolute inline-flex size-full rounded-full opacity-60 motion-safe:animate-ping", m.dot)} />}
            <span className={cn("relative inline-flex size-2 rounded-full", m.dot)} />
          </span>
          {m.name} <span className="tabular-nums">{counts[m.key] ?? 0}</span>
        </button>
      ))}
    </div>
  );
}

/** Up to three badges, then "+n": who used something when many agents did. */
export function WhoStack({ members }: { members: Member[] }) {
  return (
    <span className="flex shrink-0 items-center -space-x-1" title={members.map((m) => m.name).join(", ")}>
      {members.slice(0, 3).map((m) => <Who key={m.key} member={m} />)}
      {members.length > 3 && <span className="ps-1.5 text-[0.62rem] text-muted-foreground tabular-nums">+{members.length - 3}</span>}
    </span>
  );
}

/** A small badge with the agent's orb, ringed in its colour. */
export function Who({ member, className }: { member: Member; className?: string }) {
  return (
    <span aria-label={member.name} className={cn("inline-grid size-4 shrink-0 place-items-center rounded-full ring-2 ring-offset-0", member.ring, className)} title={member.name}>
      <Orb id={member.main ? "edith" : member.name} size={12} still />
    </span>
  );
}
