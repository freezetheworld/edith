"use client";

// The panels a selected crew agent opens in the /claude dock (docs/31 §15.4). Each attempt the agent made is its own
// child chat of the mission's lead chat, so the Tools, Changes and Terminal panels are the /agent page's own bodies
// (ActivityBody, CodeChangesBody, TerminalBody) fed with those chats: the same rows, filters, diffs and terminal. The
// numbers that only the mission knows (plan, budget, cost per ticket and model) come from GET /missions/{id}/agents/{agent}.

import { CheckIcon, CircleIcon, MessageSquareIcon, SquareIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useAgentActions, useEach } from "@/components/agent-events";
import { StatusBadge } from "@/components/kit";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import type { AgentActivity, AgentMessage, TerminalRun } from "@/lib/agent";
import { type CodeChange, type CodeChangeDto, codeChangesOf } from "@/lib/code-changes";
import type { Member } from "@/lib/crew-scope";
import { formatCompact, formatUsd } from "@/lib/monitor";
import { type AgentDetail, type AgentTask, messageTask, stopTask, type Ticket } from "@/lib/orchestra";
import type { Provider } from "@/lib/providers";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";
import { ActivityBody } from "../../agent/panels/activity-panel";
import { CodeChangesBody } from "../../agent/panels/code-changes-panel";
import { TerminalBody } from "../../agent/panels/terminal-panel";
import { ProgressBar } from "../board";
import { Orb } from "@/components/orb";

const COLOURS = [
  { dot: "bg-sky-400", ring: "ring-sky-400" },
  { dot: "bg-amber-400", ring: "ring-amber-400" },
  { dot: "bg-emerald-400", ring: "ring-emerald-400" },
  { dot: "bg-fuchsia-400", ring: "ring-fuchsia-400" },
  { dot: "bg-rose-400", ring: "ring-rose-400" },
];
const LIVE = new Set(["starting", "running", "waiting"]);
const money = (usd: number | null | undefined) => (usd === null || usd === undefined ? "no price" : formatUsd(usd));
const duration = (s: number) => (s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.floor(s / 60)}m ${Math.round(s % 60)}s` : `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`);
const tokenSum = (t: { prompt: number; completion: number }) => t.prompt + t.completion;

export type AgentScope = {
  members: Member[];
  messagesOf: (id: number) => AgentMessage[] | undefined;
  activity: AgentActivity | null;
  changes: CodeChange[];
  runs: TerminalRun[];
  providers: Provider[] | null;
  running: boolean;
};

/**
 * One agent's attempts as /agent "members": each attempt chat is opened in the live store (so its steps and terminal
 * stream in), the lead chat's crew-wide activity and changes are read once and cut down to these chats.
 */
export function useAgentScope(lead: number | null, tasks: AgentTask[], tickets: Ticket[], fallbackRuns: TerminalRun[]): AgentScope {
  const { keep, unwatch, openSession, watchTerminals } = useAgentActions();
  const keyOf = useMemo(() => new Map(tickets.map((ticket) => [ticket.id, ticket.key])), [tickets]);
  // One member per chat: a one-off attempt is its own chat, a team member's tasks all share one (named after the agent).
  const members = useMemo<Member[]>(() => {
    const byChat = new Map<number, AgentTask[]>();
    for (const task of tasks) if (task.session_id !== null) byChat.set(task.session_id, [...(byChat.get(task.session_id) ?? []), task]);
    return [...byChat.entries()].map(([chat, group], index) => {
      const only = group.length === 1 ? group[0]! : null;
      return {
        key: `c${chat}`,
        chat,
        name: only && !only.member_id ? `${(only.ticket_id !== null && keyOf.get(only.ticket_id)) || `#${only.id}`} ${only.role}` : group[0]!.agent,
        emoji: "",
        ...COLOURS[index % COLOURS.length]!,
        running: group.some((task) => LIVE.has(task.status)),
      };
    });
  }, [tasks, keyOf]);
  const ids = useMemo(() => members.map((member) => member.chat), [members]);
  const idKey = ids.join();

  useEffect(() => {
    const list = idKey ? idKey.split(",").map(Number) : [];
    for (const id of list) {
      keep(id);
      watchTerminals(id);
      void openSession(id).catch(() => undefined);
    }
    return () => {
      for (const id of list) unwatch(id);
    };
  }, [idKey, keep, unwatch, openSession, watchTerminals]);

  const messages = useEach(ids, (s, id) => s.messages[id]);
  const terminals = useEach(ids, (s, id) => s.terminals[id]);
  const touched = useEach(ids, (s, id) => s.touched[id] ?? 0).reduce((a, b) => a + b, 0);
  const messagesOf = useMemo(() => {
    const map = new Map(ids.map((id, i) => [id, messages[i]]));
    return (id: number) => map.get(id);
  }, [ids, messages]);

  const mine = useMemo(() => new Set(ids), [ids]);
  const activityApi = useApi<AgentActivity>(lead && ids.length ? `/agent/sessions/${lead}/activity?crew=true` : null, { live: touched });
  const activity = useMemo<AgentActivity | null>(() => {
    if (!activityApi.data) return null;
    const calls = activityApi.data.calls.filter((call) => call.session_id !== null && call.session_id !== undefined && mine.has(call.session_id));
    return {
      calls,
      totals: {
        calls: calls.length,
        prompt_tokens: calls.reduce((n, c) => n + c.prompt_tokens, 0),
        completion_tokens: calls.reduce((n, c) => n + c.completion_tokens, 0),
        latency_ms: calls.reduce((n, c) => n + c.latency_ms, 0),
      },
    };
  }, [activityApi.data, mine]);

  const changesApi = useApi<CodeChangeDto[]>(lead && ids.length ? `/agent/sessions/${lead}/changes` : null, { live: touched });
  const changes = useMemo(() => {
    const byPath = new Map<string, CodeChange>();
    for (const change of changesApi.data ?? []) {
      const member = members.find((m) => m.chat === change.session_id);
      if (member) byPath.set(change.path, { ...change, messageId: change.message_id, member });
    }
    for (const change of codeChangesOf(members, messagesOf)) {
      const have = byPath.get(change.path);
      if (!have || change.messageId >= have.messageId) byPath.set(change.path, { ...change, edits: Math.max(change.edits, have?.edits ?? 0) });
    }
    return [...byPath.values()].sort((a, b) => b.at.localeCompare(a.at));
  }, [changesApi.data, members, messagesOf]);

  const runs = useMemo(() => {
    const live = terminals.flatMap((list) => list ?? []);
    return (live.length ? live : fallbackRuns).slice().sort((a, b) => a.at - b.at);
  }, [terminals, fallbackRuns]);

  const providers = useApi<Provider[]>(ids.length ? "/providers" : null);
  return { members, messagesOf, activity, changes, runs, providers: providers.data, running: members.some((m) => m.running) };
}

export const ToolsPanel = ({ scope }: { scope: AgentScope }) => (
  <ActivityBody activity={scope.activity} members={scope.members} messagesOf={scope.messagesOf} providers={scope.providers} running={scope.running} />
);

export const ChangesPanel = ({ scope }: { scope: AgentScope }) => <CodeChangesBody changes={scope.changes} turnStartId={0} />;

export const TerminalPanel = ({ scope }: { scope: AgentScope }) => (
  <div className="flex min-h-0 flex-1 flex-col">
    <TerminalBody members={scope.members} runs={scope.runs} />
  </div>
);

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="flex min-w-0 flex-col rounded-lg border bg-background/40 px-2.5 py-1.5" title={hint}>
      <span className="truncate text-[0.65rem] text-muted-foreground uppercase tracking-wide">{label}</span>
      <span className="truncate font-medium text-sm tabular-nums">{value}</span>
    </div>
  );
}

const STATUS_TONE: Record<string, Tone> = { running: "info", waiting: "warning", stalled: "danger", idle: "neutral" };
const TICKET_TONE: Record<string, Tone> = { done: "success", approved: "success", in_review: "info", verifying: "info", in_progress: "info", blocked: "warning", changes_requested: "danger" };

/** Who the agent is, which models it ran on, what it has cost, and how close each running attempt is to its budget. */
export function OverviewPanel({ detail, onTicket }: { detail: AgentDetail; onTicket: (key: string) => void }) {
  const o = detail.overview;
  const t = o.totals;
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="flex items-start gap-2.5 border-b p-3">
        <Orb id={detail.agent} size={28} status={o.status === "running" ? "running" : "idle"} />
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex items-center gap-2">
            <span className="font-medium text-sm">{o.label || detail.agent}</span>
            <StatusBadge dot label={o.status} live={o.status === "running"} size="sm" tone={STATUS_TONE[o.status] ?? "neutral"} />
          </span>
          <span className="text-[11px] text-muted-foreground">{o.role}</span>
        </span>
        <span className="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] text-muted-foreground" title="The autonomy this agent runs with in this mission">
          {o.autonomy}
        </span>
      </div>

      <section className="border-b p-3">
        <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Models</h3>
        {o.models.length ? (
          <ul className="flex flex-col gap-1">
            {o.models.map((model) => (
              <li className="flex items-center gap-1.5 text-xs" key={model}>
                <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.7rem]">{model.split(" · ")[0]}</code>
                <span className="text-muted-foreground">{model.split(" · ")[1] ?? ""}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[11px] text-muted-foreground">No model call yet.</p>
        )}
      </section>

      <div className="grid grid-cols-2 gap-1.5 border-b p-2.5">
        <Stat label="Tickets" value={`${t.tickets.total} · ✓${t.tickets.done} ⟳${t.tickets.active} ✗${t.tickets.failed}`} />
        <Stat hint="Tickets done out of done + failed" label="Success" value={o.success_rate === null ? "–" : `${Math.round(o.success_rate * 100)}%`} />
        <Stat hint={`${formatCompact(t.tokens.cached)} of the prompt tokens came from the cache`} label="Tokens" value={`${formatCompact(t.tokens.prompt)} → ${formatCompact(t.tokens.completion)}`} />
        <Stat label="Cost" value={money(t.cost_usd)} />
        <div className="col-span-2">
          <Stat label="Time working" value={duration(t.seconds)} />
        </div>
      </div>

      {o.budget.length > 0 && (
        <section className="flex flex-col gap-2 border-b p-3">
          <h3 className="text-[0.65rem] text-muted-foreground uppercase tracking-wide">Budget burn</h3>
          {o.budget.map((b) => (
            <div className="flex flex-col gap-1" key={b.task_id}>
              <span className="flex items-center gap-2 text-[11px]">
                <button className="font-mono hover:underline" onClick={() => onTicket(b.ticket_key)} type="button">{b.ticket_key}</button>
                <span className="text-muted-foreground tabular-nums">{duration(b.elapsed_s)} of {duration(b.budget_s)}</span>
                <span className={cn("ms-auto tabular-nums", b.at_risk ? "text-warning-foreground" : "text-muted-foreground")}>{Math.round(b.burn * 100)}%</span>
              </span>
              <span className="h-1.5 overflow-hidden rounded-full bg-muted">
                <span className={cn("block h-full rounded-full", b.at_risk ? "bg-warning" : "bg-brand")} style={{ width: `${Math.min(100, b.burn * 100)}%` }} />
              </span>
            </div>
          ))}
        </section>
      )}

      <section className="p-3">
        <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Tickets</h3>
        <ul className="flex flex-col gap-1.5">
          {detail.tickets.map((ticket) => (
            <li key={ticket.key}>
              <button className="flex w-full flex-col gap-1 rounded-lg border px-2.5 py-2 text-start outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring" onClick={() => onTicket(ticket.key)} type="button">
                <span className="flex w-full items-center gap-2 text-[11px]">
                  <span className="font-mono">{ticket.key}</span>
                  <span className="rounded border px-1 text-[9px] text-muted-foreground">{ticket.role}</span>
                  <StatusBadge className="ms-auto" label={ticket.state.replaceAll("_", " ")} size="sm" tone={TICKET_TONE[ticket.state] ?? "neutral"} />
                </span>
                <span className="truncate font-medium text-xs">{ticket.title}</span>
                <ProgressBar progress={ticket.progress} />
                <span className="flex gap-2 text-[10px] text-muted-foreground tabular-nums">
                  <span>×{ticket.attempts}</span>
                  <span>{formatCompact(tokenSum(ticket.tokens))} tok</span>
                  <span className="ms-auto">{money(ticket.cost_usd)}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function Steer({ taskId }: { taskId: number }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    try {
      await messageTask(taskId, value);
      setText("");
    } catch (error) {
      fail(error, "Could not message the agent");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="flex items-center gap-1.5"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <input
        aria-label="Message this attempt"
        className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs outline-none placeholder:text-muted-foreground/70 focus-visible:ring-2 focus-visible:ring-ring"
        disabled={busy}
        onChange={(event) => setText(event.target.value)}
        placeholder="Tell it something mid-run…"
        value={text}
      />
      <Button disabled={busy || !text.trim()} size="xs" type="submit" variant="outline">
        <MessageSquareIcon className="size-3" /> Send
      </Button>
    </form>
  );
}

/** The running attempts: the plan with ticks, the step it is on, time against budget, and Stop / Message. */
export function LivePanel({ detail, onTicket }: { detail: AgentDetail; onTicket: (key: string) => void }) {
  const [pick, setPick] = useState<number | null>(null);
  const live = detail.live;
  const attempt = live.find((item) => item.task_id === pick) ?? live[0];
  if (!attempt) return <p className="px-6 py-8 text-center text-muted-foreground text-xs">Nothing running. When Claude starts an attempt for {detail.agent}, its plan shows up here.</p>;

  const stop = async () => {
    try {
      await stopTask(attempt.task_id);
    } catch (error) {
      fail(error, "Could not stop the attempt");
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {live.length > 1 && (
        <div className="flex gap-1 border-b px-2 py-1.5" role="tablist">
          {live.map((item) => (
            <button
              aria-selected={item.task_id === attempt.task_id}
              className={cn("rounded-full border px-2 py-0.5 font-mono text-[11px] outline-none focus-visible:ring-2 focus-visible:ring-ring", item.task_id === attempt.task_id ? "bg-accent" : "text-muted-foreground")}
              key={item.task_id}
              onClick={() => setPick(item.task_id)}
              role="tab"
              type="button"
            >
              {item.ticket_key} {item.role}
            </button>
          ))}
        </div>
      )}
      <div className="flex flex-col gap-2 border-b p-3">
        <span className="flex items-center gap-2 text-xs">
          <button className="font-mono hover:underline" onClick={() => onTicket(attempt.ticket_key)} type="button">{attempt.ticket_key}</button>
          <span className="rounded border px-1 text-[10px] text-muted-foreground">{attempt.role}</span>
          <StatusBadge dot label={attempt.stalled ? "stalled" : attempt.status} live={!attempt.stalled} size="sm" tone={attempt.stalled ? "danger" : attempt.status === "waiting" ? "warning" : "info"} />
          <Button className="ms-auto" onClick={() => void stop()} size="xs" variant="outline">
            <SquareIcon className="size-3" /> Stop
          </Button>
        </span>
        <span className="flex gap-3 text-[11px] text-muted-foreground tabular-nums">
          <span>{duration(attempt.elapsed_s)} of {duration(attempt.budget_s)}</span>
          <span>{formatCompact(attempt.tokens_used)} tok{attempt.tokens_budget ? ` of ${formatCompact(attempt.tokens_budget)}` : ""}</span>
          {attempt.approvals_pending > 0 && <span className="text-warning-foreground">{attempt.approvals_pending} waiting on you</span>}
        </span>
        {attempt.last_tool && <code className="truncate rounded bg-muted px-1.5 py-1 font-mono text-[0.68rem] text-muted-foreground">▸ {attempt.last_tool}</code>}
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-3">
        <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">
          Plan {attempt.plan_done}/{attempt.plan_total}
        </h3>
        {attempt.plan.length ? (
          <ol className="flex flex-col gap-1">
            {attempt.plan.map((step, index) => {
              const current = !step.done && step.text === attempt.current_step;
              return (
                <li className={cn("flex items-start gap-2 text-xs", step.done && "text-muted-foreground", current && "font-medium")} key={`${index}-${step.text}`}>
                  {step.done ? (
                    <CheckIcon className="mt-0.5 size-3.5 shrink-0 text-success-foreground" />
                  ) : (
                    <CircleIcon className={cn("mt-0.5 size-3.5 shrink-0", current ? "text-brand motion-safe:animate-pulse" : "text-muted-foreground/50")} />
                  )}
                  <span className={cn(step.done && "line-through decoration-muted-foreground/40")}>{step.text}</span>
                </li>
              );
            })}
          </ol>
        ) : (
          <p className="text-[11px] text-muted-foreground">The agent has not written a plan yet.</p>
        )}
      </div>
      <div className="border-t p-2">
        <Steer taskId={attempt.task_id} />
      </div>
    </div>
  );
}

/** Tokens and money per ticket and per model, and the spend over time as a small bar row. */
export function CostPanel({ detail }: { detail: AgentDetail }) {
  const series = detail.cost.series;
  const top = Math.max(1, ...series.map((point) => tokenSum(point.tokens)));
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <section className="border-b p-3">
        <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Per model</h3>
        <table className="w-full text-[11px] tabular-nums">
          <tbody>
            {detail.cost.per_model.map((row) => (
              <tr className="border-t first:border-t-0" key={row.model}>
                <td className="py-1 pe-2"><code className="font-mono text-[0.68rem]">{row.model.split(" · ")[0]}</code></td>
                <td className="py-1 pe-2 text-end text-muted-foreground">{row.calls} calls</td>
                <td className="py-1 pe-2 text-end text-muted-foreground">{formatCompact(tokenSum(row.tokens))}</td>
                <td className="py-1 text-end">{money(row.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="border-b p-3">
        <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Per ticket</h3>
        <table className="w-full text-[11px] tabular-nums">
          <tbody>
            {detail.cost.per_ticket.map((row) => (
              <tr className="border-t first:border-t-0" key={row.ticket_key}>
                <td className="py-1 pe-2 font-mono">{row.ticket_key}</td>
                <td className="py-1 pe-2 text-end text-muted-foreground">×{row.attempts}</td>
                <td className="py-1 pe-2 text-end text-muted-foreground">{formatCompact(tokenSum(row.tokens))}</td>
                <td className="py-1 text-end">{money(row.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {series.length > 0 && (
        <section className="p-3">
          <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Tokens per hour</h3>
          <div className="flex h-16 items-end gap-1">
            {series.map((point) => (
              <span
                className="min-w-1.5 flex-1 rounded-t bg-brand/70"
                key={point.at}
                style={{ height: `${Math.max(4, (tokenSum(point.tokens) / top) * 100)}%` }}
                title={`${new Date(point.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · ${formatCompact(tokenSum(point.tokens))} tokens · ${money(point.cost_usd)}`}
              />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
