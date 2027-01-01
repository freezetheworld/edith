"use client";

import { BanIcon, CheckCircle2Icon, XCircleIcon } from "lucide-react";
import Link from "next/link";
import { EmptyState, StatTile, StatusBadge, StatusDot, Timestamp } from "@/components/kit";
import { LoadError } from "@/components/studio-ui";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/use-api";
import { chatHref } from "@/lib/nav";
import { formatBytes, formatCompact, formatInt, formatMs, formatPercent, formatUptime, formatUsd } from "@/lib/monitor";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";
import { ChartCard, DayBars, DayTable, OutcomeBar, RankedBars } from "./charts";

export type PanelProps = { days: number; close: () => void; live?: number };

export function Loading({ error, retry }: { error: string | null; retry: () => void }) {
  return error ? <LoadError message={error} onRetry={retry} title="Could not load this report" /> : <div className="flex flex-col gap-3"><Skeleton className="h-20" /><Skeleton className="h-40" /></div>;
}

/** Two sections side by side when the window is wide enough. */
export const Pair = ({ children }: { children: React.ReactNode }) => <div className="grid items-start gap-6 xl:grid-cols-2">{children}</div>;

export const Tiles = ({ children }: { children: React.ReactNode }) => <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">{children}</div>;

export function TableCard({ head, rows, empty, height = "max-h-72" }: { head: string[]; rows: React.ReactNode[][]; empty: string; height?: string }) {
  if (rows.length === 0) return <p className="rounded-lg border border-dashed p-4 text-center text-muted-foreground text-sm">{empty}</p>;
  return (
    <div className={cn("overflow-auto rounded-lg border", height)}>
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-muted"><tr>{head.map((h) => <th className="px-3 py-1.5 text-start font-medium" key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr className="border-t align-top" key={i}>{r.map((c, j) => <td className="px-3 py-1.5 [overflow-wrap:anywhere]" key={j}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

// ---------- System status ----------

type Status = {
  backend: { version: string; uptime_s: number; python: string };
  database: { ok: boolean; latency_ms: number; size_bytes: number };
  browser: { started: boolean; running: boolean; url: string; human_in_control: boolean; headless: boolean; window: string | null; window_mismatch: boolean; tabs: number; mode: string };
  agent: { running: number; waiting: number; queued: number; chats: number; live_connections: number };
  vault: { files: number; bytes: number; commits: number; last_change: string | null };
  memory: { count: number };
  providers: { count: number; with_key: number; priced: number };
  last_backup: string | null;
};

export function StatusPanel({ live }: { live?: number }) {
  const { data: s, error, reload } = useApi<{ data?: never } & Status>("/monitor/status", { pollMs: 5000, poll: () => true, live });
  if (!s) return <Loading error={error} retry={reload} />;
  const backupAge = s.last_backup ? (Date.parse(s.last_backup) ? Math.floor((Date.parse(new Date().toISOString()) - Date.parse(s.last_backup)) / 864e5) : null) : null;
  const rows: { tone: Tone; title: string; value: string; detail: string }[] = [
    { tone: "success", title: "Backend", value: "Running", detail: `Up ${formatUptime(s.backend.uptime_s)} · version ${s.backend.version} · Python ${s.backend.python}` },
    { tone: s.database.ok ? "success" : "danger", title: "Database", value: s.database.ok ? "Connected" : "Down", detail: `${s.database.latency_ms} ms to answer · ${formatBytes(s.database.size_bytes)} stored` },
    { tone: s.browser.human_in_control || s.browser.window_mismatch ? "warning" : s.browser.running ? "success" : "neutral", title: "Browser", value: s.browser.human_in_control ? "You are in control" : s.browser.running ? `${s.browser.tabs} ${s.browser.tabs === 1 ? "tab" : "tabs"}` : "Off", detail: s.browser.running ? `${s.browser.window === "hidden" ? "Hidden, no window" : s.browser.window === "visible" ? "Has a window on your desktop" : "Window unknown"}${s.browser.window_mismatch ? " (differs from your setting; restart it in Settings → Agent browser)" : ""}${s.browser.url ? ` · ${s.browser.url}` : ""}` : "Starts by itself when an agent needs it. Nothing is on your screen." },
    { tone: s.agent.waiting ? "warning" : s.agent.running ? "info" : "neutral", title: "Agent", value: s.agent.running ? `${s.agent.running} working` : s.agent.waiting ? `${s.agent.waiting} waiting for you` : "Idle", detail: `${s.agent.queued} in the queue · ${s.agent.chats} chats · ${s.agent.live_connections} live ${s.agent.live_connections === 1 ? "screen" : "screens"}` },
    { tone: "success", title: "Vault", value: `${s.vault.files} files`, detail: `${formatBytes(s.vault.bytes)} · ${s.vault.commits} saved versions${s.vault.last_change ? "" : ""}` },
    { tone: "neutral", title: "Memory", value: `${s.memory.count} remembered`, detail: "Facts, preferences, people and lessons" },
    { tone: s.providers.count === 0 || s.providers.with_key < s.providers.count ? "warning" : "success", title: "AI providers", value: `${s.providers.count} connected`, detail: `${s.providers.with_key} with a key · ${s.providers.priced} with prices set` },
    { tone: backupAge === null || backupAge > 14 ? "warning" : "success", title: "Backup", value: backupAge === null ? "Never" : backupAge === 0 ? "Today" : `${backupAge} days ago`, detail: "Download one from Settings → About this agent" },
  ];
  return (
    <ul className="flex flex-col divide-y rounded-xl border">
      {rows.map((r) => (
        <li className="flex items-start gap-3 px-4 py-3" key={r.title}>
          <StatusDot className="mt-1.5" live={r.tone === "info"} tone={r.tone} />
          <div className="flex min-w-0 flex-1 flex-col"><span className="font-medium text-sm">{r.title}</span><span className="text-muted-foreground text-xs [overflow-wrap:anywhere]">{r.detail}</span></div>
          <span className="shrink-0 text-sm">{r.value}</span>
        </li>
      ))}
    </ul>
  );
}

// ---------- Tool calls ----------

export type ToolsReport = { total: number; ok: number; denied: number; error: number; tools: { name: string; calls: number; ok: number; denied: number; error: number; avg_ms: number; p95_ms: number }[]; per_day: { day: string; value: number }[]; recent: { id: number; chat_id: number; chat: string; tool: string; summary: string; status: string; ms: number; at: string }[] };
const STATUS: Record<string, { tone: Tone; label: string }> = { ok: { tone: "success", label: "Worked" }, denied: { tone: "warning", label: "Blocked" }, error: { tone: "danger", label: "Failed" } };

export function LatestCalls({ recent, close, height }: { recent: ToolsReport["recent"]; close: () => void; height?: string }) {
  return (
    <TableCard
      empty="No calls."
      height={height}
      head={["When", "Tool", "Chat", "What happened", "Result", "Took"]}
      rows={recent.map((c) => [
        <Timestamp iso={c.at} key="t" />,
        <code className="text-xs" key="n">{c.tool}</code>,
        <Link className="underline-offset-2 hover:underline" href={chatHref(c.chat_id)} key="c" onClick={close}>{c.chat}</Link>,
        c.summary,
        <StatusBadge key="s" label={STATUS[c.status]?.label ?? c.status} size="sm" tone={STATUS[c.status]?.tone ?? "neutral"} />,
        <span className="tabular-nums" key="m">{formatMs(c.ms)}</span>,
      ])}
    />
  );
}

export function ToolsPanel({ days, close, live }: PanelProps) {
  const { data: r, error, reload } = useApi<ToolsReport>(`/reports/tools?days=${days}`, { pollMs: 10000, poll: () => true, live });
  if (!r) return <Loading error={error} retry={reload} />;
  if (r.total === 0) return <EmptyState description="Once an agent uses a tool, every call shows up here with how long it took." title="No tool calls in this period" />;
  return (
    <div className="flex flex-col gap-6">
      <Tiles>
        <StatTile label="Calls" value={formatInt(r.total)} />
        <StatTile hint={`${r.ok} of ${r.total}`} label="Worked" value={formatPercent(r.ok, r.total)} />
        <StatTile label="Blocked" value={formatInt(r.denied)} />
        <StatTile label="Failed" tone={r.error ? "danger" : undefined} value={formatInt(r.error)} />
      </Tiles>
      <Pair>
        <ChartCard table={<DayTable data={r.per_day} format={formatInt} unit="Calls" />} title="Calls per day">
          <DayBars data={r.per_day} format={formatInt} unit="calls" />
        </ChartCard>
        <ChartCard title="Outcomes">
          <OutcomeBar parts={[
            { label: "Worked", value: r.ok, tone: "success", icon: <CheckCircle2Icon className="size-4 text-success-foreground" /> },
            { label: "Blocked by policy or you", value: r.denied, tone: "warning", icon: <BanIcon className="size-4 text-warning-foreground" /> },
            { label: "Failed", value: r.error, tone: "danger", icon: <XCircleIcon className="size-4 text-destructive-foreground" /> },
          ]} />
        </ChartCard>
      </Pair>
      <ChartCard note="Slowest 5% of calls (p95) shown in the table." table={<TableCard empty="" head={["Tool", "Calls", "Worked", "Average", "Slowest 5%"]} rows={r.tools.map((t) => [t.name, t.calls, formatPercent(t.ok, t.calls), formatMs(t.avg_ms), formatMs(t.p95_ms)])} />} title="By tool">
        <div className="max-h-52 overflow-y-auto pe-2">
          <RankedBars format={formatInt} rows={r.tools.map((t) => ({ name: t.name, value: t.calls, hint: `${formatMs(t.avg_ms)} average, ${formatMs(t.p95_ms)} slowest 5%` }))} />
        </div>
      </ChartCard>
      <ChartCard title="Latest calls"><LatestCalls close={close} recent={r.recent} /></ChartCard>
    </div>
  );
}

// ---------- AI usage ----------

export type UsageReport = { requests: number; prompt: number; completion: number; total: number; avg_latency_ms: number; estimated_share: number; by_model: { name: string; requests: number; prompt: number; completion: number }[]; by_provider: { name: string; requests: number; prompt: number; completion: number }[]; per_day: { day: string; value: number }[] };

export function UsagePanel({ days, live }: PanelProps) {
  const { data: r, error, reload } = useApi<UsageReport>(`/reports/usage?days=${days}`, { pollMs: 15000, poll: () => true, live });
  if (!r) return <Loading error={error} retry={reload} />;
  if (r.requests === 0) return <EmptyState description="Every model call is counted from now on: requests, tokens in and out, and how long each took." title="No model calls recorded yet" />;
  const rows = (list: UsageReport["by_model"]) => list.map((m) => ({ name: m.name, value: m.prompt + m.completion, hint: `${formatInt(m.requests)} requests · ${formatInt(m.prompt)} in · ${formatInt(m.completion)} out` }));
  return (
    <div className="flex flex-col gap-6">
      <Tiles>
        <StatTile label="Requests" value={formatInt(r.requests)} />
        <StatTile hint={`${formatCompact(r.prompt)} in · ${formatCompact(r.completion)} out`} label="Tokens" value={formatCompact(r.total)} />
        <StatTile hint="what you send, including history" label="Input tokens" value={formatCompact(r.prompt)} />
        <StatTile hint="time to a full answer" label="Average latency" value={formatMs(r.avg_latency_ms)} />
      </Tiles>
      <ChartCard note={r.estimated_share > 0 ? `${Math.round(r.estimated_share * 100)}% of calls came from a provider that reports no usage, so those are estimated at about 4 characters per token.` : undefined} table={<DayTable data={r.per_day} format={formatInt} unit="Tokens" />} title="Tokens per day">
        <DayBars data={r.per_day} format={formatCompact} unit="tokens" />
      </ChartCard>
      <Pair>
        <ChartCard title="By model"><RankedBars format={formatCompact} rows={rows(r.by_model)} /></ChartCard>
        <ChartCard title="By provider"><RankedBars format={formatCompact} rows={rows(r.by_provider)} /></ChartCard>
      </Pair>
    </div>
  );
}

// ---------- AI cost ----------

export type CostReport = { total: number; unpriced_tokens: number; estimated_tokens?: number; by_model: { name: string; requests: number; tokens: number; cost: number; priced: boolean; estimated?: boolean; source?: string }[]; per_day: { day: string; value: number }[]; providers?: { id: number; name: string; peak_now: boolean | null }[] };

export function CostPanel({ days, close, live }: PanelProps) {
  const { data: r, error, reload } = useApi<CostReport>(`/reports/cost?days=${days}`, { pollMs: 15000, poll: () => true, live });
  if (!r) return <Loading error={error} retry={reload} />;
  const own = r.by_model.filter((m) => !m.estimated);
  const estimated = r.by_model.length - own.length;
  return (
    <div className="flex flex-col gap-6">
      <Tiles>
        <StatTile hint={estimated ? "provider prices, plus list-price estimates" : "from the prices you set"} label={`Cost, ${days} days`} value={formatUsd(r.total)} />
        <StatTile hint="tokens priced at list price (no provider price)" label="Estimated" value={formatCompact(r.estimated_tokens ?? 0)} />
        <StatTile label="Provider-priced models" value={formatInt(own.length)} />
        <StatTile label="Models used" value={formatInt(r.by_model.length)} />
      </Tiles>
      {(r.providers ?? []).some((p) => p.peak_now !== null) && (
        <p className="flex flex-wrap gap-2 text-muted-foreground text-xs">
          {(r.providers ?? []).filter((p) => p.peak_now !== null).map((p) => (
            <span className="rounded-md border px-2 py-0.5" key={p.id}>
              {p.name}: <b className={p.peak_now ? "text-warning-foreground" : "text-success-foreground"}>{p.peak_now ? "peak price now" : "off-peak price now"}</b>
            </span>
          ))}
          <span>Each call is costed at the rate in force when it was made.</span>
        </p>
      )}
      {estimated > 0 && (
        <p className="rounded-lg border border-dashed p-4 text-sm">
          Models marked <b>~</b> have no price from their provider (flat plans such as a coding subscription), so they are costed at the public list price of
          the same model: what those tokens would cost on a pay-as-you-go API. Enter real prices in{" "}
          <Link className="font-medium underline" href="/settings/ai-providers" onClick={close}>Settings → AI providers</Link>.
        </p>
      )}
      {r.by_model.length > 0 && (
        <ChartCard table={<DayTable data={r.per_day} format={formatUsd} unit="Cost" />} title="Cost per day">
          <DayBars data={r.per_day} format={formatUsd} unit="USD" />
        </ChartCard>
      )}
      <ChartCard title="By model">
        <TableCard
          empty="No model calls yet."
          head={["Provider · model", "Requests", "Tokens", "Cost"]}
          rows={r.by_model.map((m) => [m.name, formatInt(m.requests), formatCompact(m.tokens), <span className="tabular-nums" key="c" title={m.source}>{m.estimated ? "~" : ""}{formatUsd(m.cost)}</span>])}
        />
      </ChartCard>
    </div>
  );
}

// ---------- Approvals and errors ----------

export function ApprovalsPanel({ days, close, live }: PanelProps) {
  const { data, error, reload } = useApi<{ id: number; chat_id: number; chat: string; action: string; decision: string; at: string }[]>(`/reports/approvals?days=${days}`, { pollMs: 10000, poll: () => true, live });
  if (!data) return <Loading error={error} retry={reload} />;
  if (data.length === 0) return <EmptyState description="When an agent asks before acting for others, the request and your decision are kept here." title="No approvals in this period" />;
  const tone: Record<string, { tone: Tone; label: string }> = { approved: { tone: "success", label: "Allowed" }, declined: { tone: "danger", label: "Declined" }, pending: { tone: "warning", label: "Waiting" } };
  return (
    <TableCard
      empty=""
      head={["When", "Chat", "What it asked to do", "Your decision"]}
      rows={data.map((a) => [<Timestamp iso={a.at} key="t" />, <Link className="underline-offset-2 hover:underline" href={chatHref(a.chat_id)} key="c" onClick={close}>{a.chat}</Link>, a.action, <StatusBadge key="d" label={tone[a.decision]?.label ?? a.decision} size="sm" tone={tone[a.decision]?.tone ?? "neutral"} />])}
    />
  );
}

export function ErrorsPanel({ days, close, live }: PanelProps) {
  const { data, error, reload } = useApi<{ errors: { id: number; chat_id: number; chat: string; message: string; at: string }[]; failed_steps: { id: number; chat_id: number; chat: string; tool: string; message: string; at: string }[] }>(`/reports/errors?days=${days}`, { pollMs: 10000, poll: () => true, live });
  if (!data) return <Loading error={error} retry={reload} />;
  if (data.errors.length + data.failed_steps.length === 0) return <EmptyState description="Failed runs and failed tool steps show up here. Nothing has failed in this period." title="No errors" />;
  const chat = (id: number, name: string) => <Link className="underline-offset-2 hover:underline" href={chatHref(id)} onClick={close}>{name}</Link>;
  return (
    <div className="flex flex-col gap-6">
      <ChartCard title={`Failed runs (${data.errors.length})`}>
        <TableCard empty="None." head={["When", "Chat", "What went wrong"]} rows={data.errors.map((e) => [<Timestamp iso={e.at} key="t" />, chat(e.chat_id, e.chat), e.message])} />
      </ChartCard>
      <ChartCard title={`Failed steps (${data.failed_steps.length})`}>
        <TableCard empty="None." head={["When", "Chat", "Tool", "What happened"]} rows={data.failed_steps.map((e) => [<Timestamp iso={e.at} key="t" />, chat(e.chat_id, e.chat), <code className="text-xs" key="n">{e.tool}</code>, e.message])} />
      </ChartCard>
    </div>
  );
}

