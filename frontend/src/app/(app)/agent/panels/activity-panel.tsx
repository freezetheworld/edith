"use client";

// The Activity tab: everything the agent did in this chat, newest at the top: each tool step (what, how long, did it work,
// what it was given and returned), each model call (which provider and model answered, tokens, time), approvals, fallbacks
// between providers, and errors. The data is the chat's own messages plus /agent/sessions/{id}/activity for the model calls.

import { AlertTriangleIcon, ChevronRightIcon, CpuIcon, InfoIcon, RouteIcon, ShieldCheckIcon, WrenchIcon } from "lucide-react";
import { useState } from "react";
import { AgentFilter, Who } from "@/components/agent-filter";
import { CodeBlock } from "@/components/rich/code-block";
import type { AgentActivity, AgentMessage } from "@/lib/agent";
import { formatUsd, priceCalls } from "@/lib/budget";
import type { Member } from "@/lib/crew-scope";
import type { Provider } from "@/lib/providers";
import { cn } from "@/lib/utils";
import { DiffView } from "../chat/steps";

type Filter = "all" | "tools" | "models" | "problems";

type Item = { who: Member } & (
  | { key: string; at: number; type: "tool"; message: AgentMessage }
  | { key: string; at: number; type: "model"; call: AgentActivity["calls"][number] }
  | { key: string; at: number; type: "approval"; message: AgentMessage }
  | { key: string; at: number; type: "route"; text: string }
  | { key: string; at: number; type: "notice" | "error"; text: string }
);

const seconds = (ms: number) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
const tokens = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(n));
const clock = (at: number) => new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function build(members: Member[], messagesOf: (id: number) => AgentMessage[] | undefined, activity: AgentActivity | null): Item[] {
  const items: Item[] = [];
  const byChat = new Map(members.map((m) => [m.chat, m]));
  for (const who of members) {
    for (const m of messagesOf(who.chat) ?? []) {
      const at = new Date(m.created_at).getTime();
      const key = `${who.key}m${m.id}`;
      if (m.kind === "tool") items.push({ who, key, at, type: "tool", message: m });
      else if (m.kind === "approval") items.push({ who, key, at, type: "approval", message: m });
      else if (m.kind === "notice" || m.kind === "error") items.push({ who, key, at, type: m.kind, text: m.content });
      else if (m.kind === "assistant" && (m.data.via?.fell_back?.length ?? 0) > 0) {
        const tried = m.data.via?.fell_back?.map((f) => `${f.provider} (${f.kind})`).join(", ");
        items.push({ who, key: `${who.key}r${m.id}`, at, type: "route", text: `Skipped ${tried}; ${m.data.via?.provider} answered` });
      }
    }
  }
  for (const c of activity?.calls ?? []) {
    const who = byChat.get(c.session_id ?? members[0]!.chat) ?? members[0]!;
    items.push({ who, key: `c${c.id}`, at: new Date(c.at).getTime(), type: "model", call: c });
  }
  return items.sort((a, b) => b.at - a.at);
}

const isProblem = (i: Item) => i.type === "error" || (i.type === "tool" && i.message.data.status !== undefined && i.message.data.status !== "ok") || (i.type === "approval" && i.message.data.state === "declined");

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="flex min-w-0 flex-col rounded-lg border bg-background/40 px-2.5 py-1.5" title={hint}>
      <span className="truncate text-[0.65rem] text-muted-foreground uppercase tracking-wide">{label}</span>
      <span className="truncate font-medium text-sm tabular-nums">{value}</span>
    </div>
  );
}

function Row({ icon, tone, children, at, detail, who }: { who?: Member; icon: React.ReactNode; tone?: "bad" | "warn" | "info"; children: React.ReactNode; at: number; detail?: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="relative ps-6">
      <span className={cn("absolute start-0 top-1 grid size-5 place-items-center rounded-full border bg-card", tone === "bad" ? "border-destructive/50 text-destructive-foreground" : tone === "warn" ? "border-warning/50 text-warning-foreground" : tone === "info" ? "border-info/40 text-info-foreground" : "text-muted-foreground")}>{icon}</span>
      <button
        aria-expanded={detail ? open : undefined}
        className="flex w-full items-start gap-2 rounded-md py-0.5 text-start text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring enabled:hover:bg-accent/40"
        disabled={!detail}
        onClick={() => setOpen(!open)}
        type="button"
      >
        <span className="flex min-w-0 flex-1 items-start gap-1.5">{who && <Who className="mt-px" member={who} />}<span className="min-w-0 flex-1">{children}</span></span>
        <span className="shrink-0 pt-px text-[0.62rem] text-muted-foreground tabular-nums">{clock(at)}</span>
        {detail && <ChevronRightIcon className={cn("mt-0.5 size-3 shrink-0 motion-control", open && "rotate-90")} />}
      </button>
      {open && detail && <div className="my-1 flex flex-col gap-1.5">{detail}</div>}
    </li>
  );
}

function ToolRow({ item, crew }: { item: Extract<Item, { type: "tool" }>; crew: boolean }) {
  const d = item.message.data;
  const bad = d.status === "error";
  const warn = d.status === "denied";
  const args = d.args && Object.keys(d.args).length ? JSON.stringify(d.args, null, 2) : "";
  const detail = args || d.diff || d.preview ? (
    <>
      {args && <CodeBlock lang="json" open={false} text={args} />}
      {d.diff ? <DiffView text={d.diff} /> : d.preview && <CodeBlock lang="text" open={false} text={d.preview} />}
    </>
  ) : undefined;
  return (
    <Row at={item.at} detail={detail} who={crew ? item.who : undefined} icon={<WrenchIcon className="size-3" />} tone={bad ? "bad" : warn ? "warn" : undefined}>
      <span className="flex flex-wrap items-baseline gap-x-2">
        <code className="rounded bg-muted px-1 font-mono text-[0.68rem]">{d.name ?? "tool"}</code>
        <span className={cn("min-w-0 break-words", bad ? "text-destructive-foreground" : warn ? "text-warning-foreground" : "text-muted-foreground")}>{item.message.content}</span>
        {d.ms !== undefined && <span className="text-muted-foreground tabular-nums">{seconds(d.ms)}</span>}
      </span>
    </Row>
  );
}

export function ActivityBody({ members, messagesOf, activity, running, providers }: { members: Member[]; messagesOf: (id: number) => AgentMessage[] | undefined; activity: AgentActivity | null; running: boolean; providers: Provider[] | null }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [who, setWho] = useState("all");
  const crew = members.length > 1;
  const everything = build(members, messagesOf, activity);
  const items = everything.filter((i) => who === "all" || i.who.key === who);
  const perAgent = Object.fromEntries(members.map((m) => [m.key, everything.filter((i) => i.type === "tool" && i.who.key === m.key).length]));
  const tools = items.filter((i) => i.type === "tool");
  const problems = items.filter(isProblem);
  const toolMs = tools.reduce((sum, i) => sum + (i.type === "tool" ? (i.message.data.ms ?? 0) : 0), 0);
  const scoped = (activity?.calls ?? []).filter((c) => who === "all" || members.find((m) => m.chat === c.session_id)?.key === who);
  const t = { calls: scoped.length, prompt_tokens: scoped.reduce((a, c) => a + c.prompt_tokens, 0), completion_tokens: scoped.reduce((a, c) => a + c.completion_tokens, 0) };
  const spend = priceCalls(scoped, providers ?? []);
  const cost = !scoped.length ? "–" : !providers ? "…" : spend.pricedTokens === 0 ? "not priced" : `${formatUsd(spend.usd)}${spend.unpricedTokens ? ` + ${tokens(spend.unpricedTokens)} unpriced` : ""}`;
  const shown = items.filter((i) => (filter === "all" ? true : filter === "tools" ? i.type === "tool" : filter === "models" ? i.type === "model" || i.type === "route" : isProblem(i)));
  const FILTERS: { id: Filter; label: string; n: number }[] = [
    { id: "all", label: "All", n: items.length },
    { id: "tools", label: "Tools", n: tools.length },
    { id: "models", label: "Models", n: t.calls },
    { id: "problems", label: "Problems", n: problems.length },
  ];
  return (
    <>
      {crew && <AgentFilter counts={perAgent} label="Filter tools by agent" members={members} onChange={setWho} value={who} />}
      <div className="grid grid-cols-2 gap-1.5 border-b p-2.5">
        <Stat label="Tool steps" value={`${tools.length}${problems.length ? ` · ${problems.length} problem${problems.length === 1 ? "" : "s"}` : ""}`} />
        <Stat hint="Time spent inside tools" label="Tool time" value={seconds(toolMs)} />
        <Stat label="Model calls" value={String(t.calls)} />
        <Stat hint="Tokens sent / received. A ~ means the provider did not report them, so they are estimated." label="Tokens" value={t.calls ? `${tokens(t.prompt_tokens)} → ${tokens(t.completion_tokens)}` : "–"} />
        <div className="col-span-2">
          <Stat hint="From the per-million-token prices set on each provider (Settings, AI providers). Tokens from a provider with no price are listed as unpriced, never counted as free. Pick an agent above to see its share." label={crew && who !== "all" ? "Cost (this agent)" : "Cost"} value={cost} />
        </div>
      </div>
      <div aria-label="Filter activity" className="flex flex-wrap gap-1 border-b px-3 py-2" role="group">
        {FILTERS.map((f) => (
          <button aria-pressed={filter === f.id} className={cn("rounded-full border px-2 py-0.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", filter === f.id ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground")} key={f.id} onClick={() => setFilter(f.id)} type="button">
            {f.label} {f.n}
          </button>
        ))}
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-3">
        {running && <p className="shimmer-text mb-2 ms-6 text-muted-foreground text-xs">Working…</p>}
        {shown.length === 0 ? (
          <p className="px-2 py-8 text-center text-muted-foreground text-sm">{items.length === 0 ? "Every tool the agent uses and every model call it makes shows up here, with timings." : "Nothing matches that filter."}</p>
        ) : (
          <ol className="relative flex flex-col gap-1.5 before:absolute before:start-2.5 before:top-2 before:bottom-2 before:w-px before:bg-border">
            {shown.map((item) => {
              switch (item.type) {
                case "tool":
                  return <ToolRow crew={crew} item={item} key={item.key} />;
                case "model":
                  return (
                    <Row at={item.at} who={crew ? item.who : undefined} icon={<CpuIcon className="size-3" />} key={item.key} tone="info">
                      <span className="flex flex-wrap items-baseline gap-x-2">
                        <span className="font-medium">{item.call.provider}</span>
                        <code className="rounded bg-muted px-1 font-mono text-[0.68rem]">{item.call.model}</code>
                        <span className="text-muted-foreground tabular-nums">
                          {item.call.estimated ? "~" : ""}
                          {tokens(item.call.prompt_tokens)} in · {tokens(item.call.completion_tokens)} out · {seconds(item.call.latency_ms)}
                        </span>
                      </span>
                    </Row>
                  );
                case "approval":
                  return (
                    <Row at={item.at} who={crew ? item.who : undefined} icon={<ShieldCheckIcon className="size-3" />} key={item.key} tone={item.message.data.state === "declined" ? "warn" : undefined}>
                      <span className="text-muted-foreground">
                        {item.message.data.state === "approved" ? "You allowed" : item.message.data.state === "declined" ? "You declined" : "Waiting for you:"} {item.message.content.split("\n")[0]}
                      </span>
                    </Row>
                  );
                case "route":
                  return (
                    <Row at={item.at} who={crew ? item.who : undefined} icon={<RouteIcon className="size-3" />} key={item.key} tone="warn">
                      <span className="text-muted-foreground">{item.text}</span>
                    </Row>
                  );
                case "error":
                  return (
                    <Row at={item.at} who={crew ? item.who : undefined} icon={<AlertTriangleIcon className="size-3" />} key={item.key} tone="bad">
                      <span className="break-words text-destructive-foreground">{item.text}</span>
                    </Row>
                  );
                default:
                  return (
                    <Row at={item.at} who={crew ? item.who : undefined} icon={<InfoIcon className="size-3" />} key={item.key}>
                      <span className="break-words text-muted-foreground">{item.text}</span>
                    </Row>
                  );
              }
            })}
          </ol>
        )}
      </div>
    </>
  );
}
