"use client";

// The first page of AI analytics: the numbers that matter from every other page, each leading to its details.

import { ArrowRightIcon, CheckCircle2Icon, ClockIcon, XCircleIcon } from "lucide-react";
import { useApi } from "@/hooks/use-api";
import { formatCompact, formatInt, formatMs, formatPercent, formatUsd, type MonitorId } from "@/lib/monitor";
import { cn } from "@/lib/utils";
import { ChartCard, DayBars, DayTable, OutcomeBar, RankedBars } from "./charts";
import { type CostReport, LatestCalls, Loading, Pair, type ToolsReport, type UsageReport } from "./panels";

type AgentReport = { chats_total: number; chats_new: number; messages: number; steps: number; errors: number; steps_per_chat: number; approvals: { approved: number; declined: number; pending: number }; goals: Record<string, number>; messages_per_day: { day: string; value: number }[] };

function Details({ to, go, label }: { to: MonitorId; go: (id: MonitorId) => void; label: string }) {
  return (
    <button className="inline-flex items-center gap-1 text-muted-foreground text-xs outline-none hover:text-foreground focus-visible:underline" onClick={() => go(to)} type="button">
      {label} <ArrowRightIcon className="size-3" />
    </button>
  );
}

const Tile = ({ to, go, ...tile }: React.ComponentProps<typeof DigitalStat> & { to: MonitorId; go: (id: MonitorId) => void }) => (
  <button className="rounded-xl text-start outline-none motion-control hover:-translate-y-0.5 focus-visible:ring-2 focus-visible:ring-ring" onClick={() => go(to)} type="button">
    <DigitalStat {...tile} className="h-full" />
  </button>
);

/** A stat with its number on a seven-segment readout, the way an instrument would show it. */
function DigitalStat({ label, value, hint, className }: { label: string; value: string; hint?: React.ReactNode; className?: string }) {
  const digits = Math.max(4, value.length);
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5 rounded-xl border bg-card px-4 py-3", className)}>
      <span className="truncate text-muted-foreground text-xs">{label}</span>
      <span className="flex min-w-0 items-center overflow-hidden rounded-md bg-zinc-950 px-2.5 py-1.5 shadow-[inset_0_1px_6px_rgba(0,0,0,0.9)] ring-1 ring-emerald-400/10 [container-type:inline-size]">
        <span className="whitespace-nowrap font-digital text-[1.35rem] text-emerald-300 leading-none tracking-[0.06em] [text-shadow:0_0_12px_rgba(110,231,183,0.45)]" style={{ fontSize: `min(1.35rem, calc(100cqw / ${digits * 1.02}))` }}>{value}</span>
      </span>
      {hint && <span className="text-[0.7rem] text-muted-foreground leading-snug">{hint}</span>}
    </div>
  );
}

export function OverviewPanel({ days, go, close, live }: { days: number; go: (id: MonitorId) => void; close: () => void; live?: number }) {
  const opts = { pollMs: 15000, poll: () => true, live };
  const agent = useApi<AgentReport>(`/reports/agent?days=${days}`, opts);
  const tools = useApi<ToolsReport>(`/reports/tools?days=${days}`, opts);
  const usage = useApi<UsageReport>(`/reports/usage?days=${days}`, opts);
  const cost = useApi<CostReport>(`/reports/cost?days=${days}`, opts);
  const [a, t, u, c] = [agent.data, tools.data, usage.data, cost.data];
  if (!a || !t || !u || !c) return <Loading error={agent.error ?? tools.error ?? usage.error ?? cost.error} retry={() => void Promise.all([agent.reload(), tools.reload(), usage.reload(), cost.reload()])} />;
  const goals = Object.entries(a.goals);
  return (
    <div className="flex flex-col gap-6">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 2xl:grid-cols-6">
        <DigitalStat hint={`${formatInt(a.chats_new)} new`} label="Chats" value={formatInt(a.chats_total)} />
        <Tile go={go} hint={`${a.steps_per_chat} per new chat`} label="Tool calls" to="tools" value={formatInt(t.total)} />
        <Tile go={go} hint={`${formatPercent(t.ok, t.total)} of ${formatInt(t.total)} calls`} label="Tools worked" to="tools" value={formatInt(t.ok)} />
        <Tile go={go} hint={`${formatMs(u.avg_latency_ms)} average`} label="Model requests" to="usage" value={formatInt(u.requests)} />
        <Tile go={go} hint={`${formatInt(u.prompt)} in · ${formatInt(u.completion)} out`} label="Tokens" to="usage" value={formatInt(u.total)} />
        <Tile go={go} hint={c.estimated_tokens ? `${formatInt(c.estimated_tokens)} tokens at list price` : "from provider prices"} label="Cost" to="cost" value={formatUsd(c.total)} />
      </div>
      <Pair>
        <ChartCard table={<DayTable data={a.messages_per_day} format={formatInt} unit="Messages" />} title="Messages per day">
          <DayBars data={a.messages_per_day} format={formatInt} unit="messages" />
        </ChartCard>
        <ChartCard table={<DayTable data={u.per_day} format={formatInt} unit="Tokens" />} title="Tokens per day">
          <DayBars data={u.per_day} format={formatCompact} unit="tokens" />
        </ChartCard>
      </Pair>
      <Pair>
        <section className="flex flex-col gap-2">
          <div className="flex items-center justify-between"><h3 className="font-medium text-sm">Most used tools</h3><Details go={go} label="All tool calls" to="tools" /></div>
          <RankedBars format={formatInt} rows={t.tools.slice(0, 6).map((x) => ({ name: x.name, value: x.calls, hint: `${formatPercent(x.ok, x.calls)} worked · ${formatMs(x.avg_ms)} average` }))} />
        </section>
        <section className="flex flex-col gap-2">
          <div className="flex items-center justify-between"><h3 className="font-medium text-sm">Most used models</h3><Details go={go} label="All models" to="usage" /></div>
          <RankedBars format={formatCompact} rows={u.by_model.slice(0, 6).map((m) => ({ name: m.name, value: m.prompt + m.completion, hint: `${formatInt(m.requests)} requests` }))} />
        </section>
      </Pair>
      <Pair>
        <section className="flex flex-col gap-2">
          <div className="flex items-center justify-between"><h3 className="font-medium text-sm">Approvals</h3><Details go={go} label="All approvals" to="approvals" /></div>
          <OutcomeBar parts={[
            { label: "Allowed", value: a.approvals.approved, tone: "success", icon: <CheckCircle2Icon className="size-4 text-success-foreground" /> },
            { label: "Declined", value: a.approvals.declined, tone: "danger", icon: <XCircleIcon className="size-4 text-destructive-foreground" /> },
            { label: "Waiting", value: a.approvals.pending, tone: "warning", icon: <ClockIcon className="size-4 text-warning-foreground" /> },
          ]} />
        </section>
        <section className="flex flex-col gap-2">
          <div className="flex items-center justify-between"><h3 className="font-medium text-sm">Errors and goals</h3><Details go={go} label={`${formatInt(a.errors)} errors`} to="errors" /></div>
          {goals.length === 0 ? <p className="text-muted-foreground text-sm">No goals yet. Start one in a chat with /goal.</p> : (
            <ul className="flex flex-wrap gap-2">{goals.map(([state, n]) => <li className="rounded-full bg-muted px-3 py-1 text-sm" key={state}>{state} <span className="text-muted-foreground tabular-nums">{n}</span></li>)}</ul>
          )}
        </section>
      </Pair>
      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between"><h3 className="font-medium text-sm">Latest calls</h3><Details go={go} label="All tool calls" to="tools" /></div>
        <LatestCalls close={close} height="max-h-52" recent={t.recent} />
      </section>
    </div>
  );
}
