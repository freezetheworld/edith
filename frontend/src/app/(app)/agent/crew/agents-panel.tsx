"use client";

// The Agents panel: the crew this chat started, in detail. Each agent shows what it was asked, what it is doing right now (its
// latest steps), how much of its step and time budget it has used, which providers answered, whether it needs your approval, and
// what it concluded. With no crew yet (or none working) it says so, and lists the agents EDITH can call on, with prompts to try.

import { CheckIcon, ExternalLinkIcon, ShieldQuestionIcon, UsersIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { FileCards } from "@/components/file-cards";
import { Button } from "@/components/ui/button";
import type { CrewMember, RosterAgent } from "@/lib/agent";
import { cn } from "@/lib/utils";
import { Orb } from "@/components/orb";

const open = (id: number) => {
  window.location.hash = `#chat-${id}`;
};
/** Put text in the composer (the chat listens for this). */
const ask = (text: string) => window.dispatchEvent(new CustomEvent("edith:draft", { detail: text }));

const TRIES: { agent: string; label: string; prompt: string }[] = [
  { agent: "mythos", label: "Spec, build and review a change", prompt: "Work as a crew on this change: delegate to mythos (write the spec), then arkhic (build it and prove it), then kritarch (review it). The change: " },
  { agent: "argonaut", label: "Research a question with two agents at once", prompt: "Delegate in parallel: argonaut (find the best current approach to ...) and mythos (turn what we know about ... into a checkable spec). Then combine the answers." },
  { agent: "morphe", label: "Polish a screen", prompt: "Delegate to morphe: look at the page ... and improve its layout, spacing and wording in small steps; then kritarch reviews it." },
];

const seconds = (s: number) => (s >= 60 ? `${Math.floor(s / 60)}m ${Math.round(s % 60)}s` : `${Math.round(s)}s`);

/** The time, ticking once a second while `active`, so elapsed-time bars move on their own. */
function useNow(active: boolean) {
  const [now, setNow] = useState(0);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const timer = active ? setInterval(tick, 1000) : undefined;
    return () => {
      clearTimeout(first);
      if (timer) clearInterval(timer);
    };
  }, [active]);
  return now;
}

function Bar({ value, max, label }: { value: number; max: number; label: string }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return (
    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
      <span className="flex justify-between text-[0.62rem] text-muted-foreground tabular-nums">
        <span>{label}</span>
        <span>{max > 0 ? `${pct}%` : "no limit"}</span>
      </span>
      <span className="h-1 overflow-hidden rounded-full bg-muted">
        <span className={cn("block h-full rounded-full motion-control", pct > 85 ? "bg-warning" : "bg-info")} style={{ width: `${pct}%` }} />
      </span>
    </span>
  );
}

function AgentCard({ m }: { m: CrewMember }) {
  const [full, setFull] = useState(false);
  const running = m.status === "running" && !m.needs_you;
  const now = useNow(m.status === "running");
  const elapsed = Math.max(0, ((m.status === "running" ? now : new Date(m.updated).getTime()) - new Date(m.started).getTime()) / 1000);
  return (
    <li className="flex flex-col gap-2 rounded-xl border p-2.5">
      <div className="flex items-center gap-2.5">
        <span className="relative grid size-9 shrink-0 place-items-center">
          <span className={cn("absolute inset-0 rounded-full border", m.needs_you ? "border-warning/60 motion-safe:animate-pulse" : running ? "border-info/30" : "border-border")} />
          {running && <span aria-hidden="true" className="absolute inset-0 rounded-full border-2 border-transparent border-t-info motion-safe:animate-spin" />}
          <Orb id={m.agent} size={26} status={m.needs_you ? "waiting" : running ? "running" : "idle"} still={!running && !m.needs_you} />
          {m.status === "idle" && m.answer && (
            <span className="anim-pop absolute -end-0.5 -bottom-0.5 grid size-4 place-items-center rounded-full bg-success text-success-foreground">
              <CheckIcon className="size-3" />
            </span>
          )}
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="font-medium text-sm">{m.label.replace(/^\S+\s/, "")}</span>
          <span className="truncate text-muted-foreground text-xs">{m.role}</span>
        </span>
        <Button aria-label={`Open ${m.label}'s chat`} onClick={() => open(m.id)} size="icon-sm" title="Open its chat" variant="ghost">
          <ExternalLinkIcon />
        </Button>
      </div>
      <p className="line-clamp-3 text-muted-foreground text-xs" title={m.task}>{m.task}</p>
      {m.needs_you && (
        <p className="flex items-center gap-1.5 rounded-md bg-warning/10 px-2 py-1 text-warning-foreground text-xs">
          <ShieldQuestionIcon className="size-3.5 shrink-0" /> Needs your approval, shown in the chat
        </p>
      )}
      {m.status === "running" && m.recent.length > 0 && (
        <ul className="flex flex-col gap-0.5 border-s ps-2.5 text-[0.7rem] text-muted-foreground">
          {m.recent.map((r, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a short list that only grows at its end
            <li className={cn("truncate", i === m.recent.length - 1 && "text-foreground")} key={i}>{r}</li>
          ))}
        </ul>
      )}
      <div className="flex gap-3">
        <Bar label={`${m.steps}/${m.max_steps} steps`} max={m.max_steps} value={m.steps} />
        <Bar label={seconds(elapsed)} max={m.max_seconds} value={elapsed} />
      </div>
      <p className="flex flex-wrap items-center gap-x-2 text-[0.65rem] text-muted-foreground">
        {m.providers.length > 0 ? <span>{m.providers.join(", ")}</span> : <span>no model call yet</span>}
        <span>· {m.model_calls} call{m.model_calls === 1 ? "" : "s"}</span>
        <span>· {m.autonomy === "read_only" ? "read-only" : m.autonomy === "ask" ? "asks first" : "acts on its own"}</span>
      </p>
      {m.answer && (
        <div className="rounded-lg bg-muted/40 p-2 text-xs">
          <p className={cn("whitespace-pre-wrap break-words", !full && "line-clamp-6")}>{m.answer}</p>
          {m.answer.length > 280 && (
            <button className="mt-1 text-brand outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setFull(!full)} type="button">
              {full ? "Show less" : "Show all"}
            </button>
          )}
        </div>
      )}
      {m.answer && <FileCards compact text={m.answer} />}
    </li>
  );
}

function Empty({ roster }: { roster: RosterAgent[] }) {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-3">
      <div className="flex flex-col items-center gap-1.5 px-2 pt-4 text-center">
        <span className="grid size-11 place-items-center rounded-full border text-muted-foreground">
          <UsersIcon className="size-5" />
        </span>
        <h3 className="font-medium text-sm">No agents working</h3>
        <p className="max-w-64 text-muted-foreground text-xs">Ask EDITH to split work across her crew. They run side by side, never do more than this chat allows, and show up here live.</p>
      </div>
      <section aria-label="Try" className="flex flex-col gap-1.5">
        <h4 className="px-1 font-medium text-[0.65rem] text-muted-foreground uppercase tracking-wide">Try</h4>
        {TRIES.map((t) => (
          <button className="flex items-center gap-2 rounded-lg border px-2.5 py-2 text-start text-xs outline-none hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring" key={t.label} onClick={() => ask(t.prompt)} type="button">
            <Orb id={t.agent} size={16} still />
            {t.label}
          </button>
        ))}
      </section>
      {roster.length > 0 && (
        <section aria-label="The crew" className="flex flex-col gap-1.5">
          <h4 className="px-1 font-medium text-[0.65rem] text-muted-foreground uppercase tracking-wide">The crew</h4>
          <ul className="flex flex-col gap-1">
            {roster.map((a) => (
              <li key={a.name}>
                <button className="flex w-full items-start gap-2.5 rounded-lg px-2 py-1.5 text-start outline-none hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring" onClick={() => ask(`Delegate to ${a.name}: `)} title={a.voice} type="button">
                  <Orb className="m-1" id={a.name} size={24} still />
                  <span className="flex min-w-0 flex-col">
                    <span className="text-sm">
                      <span className="font-medium">{a.name.charAt(0).toUpperCase() + a.name.slice(1)}</span>
                      <span className="ms-2 text-[0.65rem] text-muted-foreground">{a.tier === "free" ? "free tier" : "paid"} · {a.autonomy === "read_only" ? "read-only" : a.autonomy === "ask" ? "asks first" : "acts"}</span>
                    </span>
                    <span className="line-clamp-2 text-muted-foreground text-xs">{a.role}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

export function AgentsBody({ crew, roster }: { crew: CrewMember[]; roster: RosterAgent[] }) {
  if (crew.length === 0) return <Empty roster={roster} />;
  const working = crew.filter((m) => m.status === "running").length;
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-3">
      <p className={cn("flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs", working ? "bg-info/10 text-info-foreground" : "bg-muted/50 text-muted-foreground")}>
        {working ? <span aria-hidden="true" className="size-2 rounded-full bg-info motion-safe:animate-pulse" /> : <CheckIcon className="size-3.5" />}
        {working ? `${working} of ${crew.length} working` : `No agents working right now · ${crew.length} finished`}
      </p>
      <ul className="flex flex-col gap-2">
        {[...crew].reverse().map((m) => (
          <AgentCard key={m.id} m={m} />
        ))}
      </ul>
    </div>
  );
}
