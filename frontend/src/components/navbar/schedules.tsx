"use client";

// The navbar calendar: every scheduled job, every run it made, and everything about each run.
// The dial is the centrepiece: 24 hours with midnight at the top, one ring per day (today outermost), each run a dot at the
// time it fired, and the next 24 hours of fires as hollow marks on the outer track.

import {
  AlertTriangleIcon,
  ArrowLeftIcon,
  BotIcon,
  CalendarClockIcon,
  CalendarIcon,
  ChevronRightIcon,
  CircleDashedIcon,
  CornerDownRightIcon,
  ExternalLinkIcon,
  HandIcon,
  MessageSquareTextIcon,
  PauseIcon,
  PlayIcon,
  RepeatIcon,
  TimerIcon,
  UserIcon,
  WrenchIcon,
  XIcon,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useLiveUpdates } from "@/components/agent-events";
import { ConfirmDialog, SegmentedControl, StatusBadge } from "@/components/kit";
import { RichText } from "@/components/rich/rich-text";
import { Button } from "@/components/ui/button";
import { Dialog, DialogDescription, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { toastManager } from "@/components/ui/toast";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { dateFormat, tokens } from "@/lib/format";
import { chatHref } from "@/lib/nav";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";

/* ---------- data ---------- */

type JobState = "active" | "paused" | "done" | "cancelled";
type RunStatus = "done" | "error" | "blocked" | "running" | "waiting" | "empty";

type Job = {
  id: number;
  prompt: string;
  state: JobState;
  next_run: string | null;
  every_s: number | null;
  autonomy: string;
  created_by: number | null;
  created_by_title: string | null;
  created_at: string;
  last_run: string | null;
  cancelled_at: string | null;
  upcoming: string[];
  run_ids: number[];
  runs: number;
  ok_runs: number;
  cost: number;
  tokens: number;
};

type ModelUse = { model: string; calls: number; input: number; cached: number; output: number; latency_ms: number; cost: number };

type Run = {
  session_id: number;
  job_id: number;
  title: string;
  status: RunStatus;
  autonomy: string;
  scheduled_for: string | null;
  fired_at: string;
  late_s: number | null;
  ended_at: string;
  duration_s: number;
  messages: number;
  tool_calls: number;
  tool_errors: number;
  tools: { name: string; count: number }[];
  errors: number;
  approvals: number;
  delegated: number;
  model_calls: number;
  tokens: { input: number; cached: number; output: number };
  cost: number | null;
  priced: boolean;
  models: ModelUse[];
  answer_preview: string;
};

type Step = {
  id: number;
  kind: "user" | "assistant" | "tool" | "approval" | "error";
  at: string;
  offset_s: number;
  content: string;
  name: string | null;
  ok: boolean | null;
  ms: number | null;
  args: string | null;
  result: string | null;
  state: string | null;
  via: { provider?: string; model?: string } | string | null;
};

type RunDetail = Run & { answer: string; error_text: string; steps: Step[] };
type Overview = { now: string; tick_s: number; jobs: Job[]; runs: Run[]; runs_total: number };

const RUN_META: Record<RunStatus, { label: string; tone: Tone; color: string }> = {
  done: { label: "Finished", tone: "success", color: "var(--success)" },
  error: { label: "Failed", tone: "danger", color: "var(--destructive)" },
  blocked: { label: "Waiting on you", tone: "warning", color: "var(--warning)" },
  running: { label: "Running", tone: "info", color: "var(--brand)" },
  waiting: { label: "Waiting", tone: "info", color: "var(--brand)" },
  empty: { label: "No answer", tone: "neutral", color: "var(--muted-foreground)" },
};

const JOB_META: Record<JobState, { label: string; tone: Tone }> = {
  active: { label: "Scheduled", tone: "info" },
  paused: { label: "Paused", tone: "warning" },
  done: { label: "Ran once", tone: "success" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

/* ---------- formatting ---------- */

const clock = dateFormat({ hour: "2-digit", minute: "2-digit" });
const dayClock = dateFormat({ weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fullClock = dateFormat({ weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short" });
const zone = typeof Intl !== "undefined" ? Intl.DateTimeFormat().resolvedOptions().timeZone : "";

function span(s: number): string {
  const a = Math.abs(s);
  if (a < 1) return `${Math.round(a * 1000)} ms`;
  if (a < 60) return `${a < 10 ? a.toFixed(1) : Math.round(a)} s`;
  const m = Math.floor(a / 60);
  if (m < 60) return `${m} min ${Math.round(a % 60)} s`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h} h ${m % 60} min`;
  return `${Math.floor(h / 24)} d ${h % 24} h`;
}

function cadence(every: number | null): string {
  if (!every) return "Once";
  const units: [number, string][] = [[604800, "week"], [86400, "day"], [3600, "hour"], [60, "minute"]];
  for (const [n, name] of units) {
    if (every % n === 0) {
      const k = every / n;
      return k === 1 ? `Every ${name}` : `Every ${k} ${name}s`;
    }
  }
  return `Every ${span(every)}`;
}

function countdown(ms: number): string {
  if (ms <= 0) return "due now";
  const s = Math.round(ms / 1000);
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `in ${d} d ${h} h`;
  if (h) return `in ${h} h ${m} min`;
  if (m) return `in ${m} min ${s % 60} s`;
  return `in ${s} s`;
}

function usd(n: number | null): string {
  if (n == null) return "—";
  if (n === 0) return "$0";
  if (n < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

function headline(prompt: string): string {
  return prompt.split("\n").find((l) => l.trim())?.trim() ?? "Untitled";
}

function useNow(ms: number, on: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms, on]);
  return now;
}

/* ---------- the dial ---------- */

const DAYS = 7;
const SIZE = 300;
const C = SIZE / 2;

function angleOf(d: Date): number {
  return ((d.getHours() * 60 + d.getMinutes() + d.getSeconds() / 60) / 1440) * 360;
}

function polar(r: number, deg: number): [number, number] {
  const a = ((deg - 90) * Math.PI) / 180;
  return [C + r * Math.cos(a), C + r * Math.sin(a)];
}

function arc(r: number, from: number, to: number): string {
  const [x1, y1] = polar(r, from);
  const [x2, y2] = polar(r, to);
  const large = (to - from + 360) % 360 > 180 ? 1 : 0;
  return `M ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2}`;
}

function dayIndex(d: Date, now: Date): number {
  const a = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const b = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  return Math.round((b - a) / 86400000);
}

function Dial({ runs, jobs, now, selectRun, selectJob, selectedRun }: { runs: Run[]; jobs: Job[]; now: number; selectRun: (id: number) => void; selectJob: (id: number) => void; selectedRun: number | null }) {
  const today = new Date(now);
  const outer = 116; // future track
  const ring = (i: number) => 102 - i * 11; // day i back from today
  const night = { from: 22 * 15, to: 6 * 15 }; // 22:00 → 06:00 in degrees
  const placed = runs
    .map((r) => ({ r, d: new Date(r.fired_at) }))
    .map(({ r, d }) => ({ r, d, i: dayIndex(d, today) }))
    .filter((x) => x.i >= 0 && x.i < DAYS);
  const fires = jobs
    .filter((j) => j.state === "active")
    .flatMap((j) => j.upcoming.map((u) => ({ j, d: new Date(u) })))
    .filter(({ d }) => d.getTime() > now && d.getTime() - now <= 86400000);
  const handA = angleOf(today);
  const [hx, hy] = polar(outer + 6, handA);
  const older = runs.length - placed.length;

  return (
    <figure className="relative mx-auto w-full max-w-[300px]">
      <svg aria-label="The last seven days of runs and the next 24 hours of scheduled fires, on a 24-hour clock" className="block h-auto w-full" role="img" viewBox={`0 0 ${SIZE} ${SIZE}`}>
        {/* the overnight band, where most unattended work is meant to happen */}
        <path d={arc(78, night.from, night.to)} fill="none" stroke="var(--foreground)" strokeOpacity="0.05" strokeWidth="80" />
        {Array.from({ length: DAYS }, (_, i) => (
          <circle cx={C} cy={C} fill="none" key={i} r={ring(i)} stroke="var(--foreground)" strokeDasharray={i === 0 ? undefined : "1 3"} strokeOpacity={i === 0 ? 0.22 : 0.12} />
        ))}
        <circle cx={C} cy={C} fill="none" r={outer} stroke="var(--brand)" strokeOpacity="0.35" />
        {Array.from({ length: 24 }, (_, h) => {
          const major = h % 6 === 0;
          const [x1, y1] = polar(outer + 3, h * 15);
          const [x2, y2] = polar(outer + (major ? 10 : 6), h * 15);
          const [tx, ty] = polar(outer + 20, h * 15);
          return (
            <g key={h}>
              <line stroke="var(--foreground)" strokeOpacity={major ? 0.6 : 0.25} x1={x1} x2={x2} y1={y1} y2={y2} />
              {major && (
                <text className="fill-muted-foreground font-medium text-[9px] tabular-nums" dominantBaseline="middle" textAnchor="middle" x={tx} y={ty}>
                  {String(h).padStart(2, "0")}
                </text>
              )}
            </g>
          );
        })}
        {/* now */}
        <line stroke="var(--brand)" strokeLinecap="round" strokeWidth="1.5" x1={polar(30, handA)[0]} x2={hx} y1={polar(30, handA)[1]} y2={hy} />
        <circle cx={hx} cy={hy} fill="var(--brand)" r="3" />
        {fires.map(({ j, d }) => {
          const [x, y] = polar(outer, angleOf(d));
          return (
            <Tooltip key={`${j.id}-${d.toISOString()}`}>
              <TooltipTrigger render={<g className="cursor-pointer outline-none" onClick={() => selectJob(j.id)} />}>
                <circle cx={x} cy={y} fill="var(--background)" r="4.5" stroke="var(--brand)" strokeWidth="1.6" />
              </TooltipTrigger>
              <TooltipPopup>
                Job {j.id} fires {dayClock.format(d)}: {headline(j.prompt).slice(0, 60)}
              </TooltipPopup>
            </Tooltip>
          );
        })}
        {placed.map(({ r, d, i }) => {
          const [x, y] = polar(ring(i), angleOf(d));
          const meta = RUN_META[r.status];
          const on = selectedRun === r.session_id;
          return (
            <Tooltip key={r.session_id}>
              <TooltipTrigger render={<g className="cursor-pointer outline-none" onClick={() => selectRun(r.session_id)} />}>
                {on && <circle cx={x} cy={y} fill="none" r="7" stroke="var(--foreground)" strokeWidth="1.2" />}
                <circle cx={x} cy={y} fill={meta.color} r={i === 0 ? 4 : 3.2} stroke="var(--background)" strokeWidth="1" />
              </TooltipTrigger>
              <TooltipPopup>
                {meta.label} · job {r.job_id} · {dayClock.format(d)} · {span(r.duration_s)}
              </TooltipPopup>
            </Tooltip>
          );
        })}
      </svg>
      <figcaption className="mt-1 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
        <span className="flex items-center gap-1"><span className="size-2 rounded-full border-[1.5px] border-brand" />next 24 h</span>
        <span className="flex items-center gap-1"><span className="size-2 rounded-full bg-success" />finished</span>
        <span className="flex items-center gap-1"><span className="size-2 rounded-full bg-destructive" />failed</span>
        <span className="flex items-center gap-1"><span className="size-2 rounded-full bg-warning" />needs you</span>
        <span>rings: today outside, 6 days back inside{older > 0 ? `; ${older} older not shown` : ""}</span>
      </figcaption>
    </figure>
  );
}

function NextUp({ jobs, now, selectJob }: { jobs: Job[]; now: number; selectJob: (id: number) => void }) {
  const next = jobs
    .filter((j) => j.state === "active" && j.next_run)
    .map((j) => ({ j, t: Date.parse(j.next_run as string) }))
    .sort((a, b) => a.t - b.t)[0];
  if (!next) {
    return (
      <div className="text-center">
        <p className="font-heading font-semibold text-lg">Nothing scheduled</p>
        <p className="mt-1 text-muted-foreground text-xs">Ask EDITH: “every weekday at 4am, check my LinkedIn messages”.</p>
      </div>
    );
  }
  return (
    <button className="group block w-full rounded-xl px-2 py-1 text-center outline-none motion-control hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring" onClick={() => selectJob(next.j.id)} type="button">
      <p className="text-muted-foreground text-xs">Next run {clock.format(new Date(next.t))}</p>
      <p className="font-heading font-semibold text-3xl tabular-nums tracking-tight">{countdown(next.t - now).replace("in ", "")}</p>
      <p className="mt-1 line-clamp-2 text-muted-foreground text-xs group-hover:text-foreground">{headline(next.j.prompt)}</p>
    </button>
  );
}

function Totals({ data }: { data: Overview }) {
  const runs = data.runs;
  const ok = runs.filter((r) => r.status === "done").length;
  const cost = runs.reduce((a, r) => a + (r.cost ?? 0), 0);
  const tok = runs.reduce((a, r) => a + r.tokens.input + r.tokens.output, 0);
  const time = runs.reduce((a, r) => a + r.duration_s, 0);
  const cells: [string, string][] = [
    ["Scheduled", String(data.jobs.filter((j) => j.state === "active" || j.state === "paused").length)],
    ["Runs", String(data.runs_total)],
    ["Finished", runs.length ? `${Math.round((ok / runs.length) * 100)}%` : "—"],
    ["Agent time", runs.length ? span(time) : "—"],
    ["Tokens", tokens(tok)],
    ["Spent", usd(cost)],
  ];
  return (
    <dl className="grid grid-cols-3 border-t">
      {cells.map(([k, v], i) => (
        <div className={cn("px-3 py-2.5", i % 3 !== 2 && "border-e", i < 3 && "border-b")} key={k}>
          <dt className="text-[10px] text-muted-foreground">{k}</dt>
          <dd className="font-heading font-semibold text-sm tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/* ---------- lists ---------- */

function RunStrip({ ids, byId, selected }: { ids: number[]; byId: Map<number, Run>; selected?: number | null }) {
  const last = ids.slice(0, 14).reverse();
  if (!last.length) return <span className="text-[10px] text-muted-foreground">no runs yet</span>;
  return (
    <span aria-label={`${ids.length} runs`} className="flex items-center gap-[3px]">
      {last.map((id) => {
        const r = byId.get(id);
        return <span className={cn("h-3 w-1.5 rounded-[2px]", selected === id && "outline outline-1 outline-foreground outline-offset-1")} key={id} style={{ background: r ? RUN_META[r.status].color : "var(--muted)" }} />;
      })}
    </span>
  );
}

function JobRow({ job, now, byId, active, onClick }: { job: Job; now: number; byId: Map<number, Run>; active: boolean; onClick: () => void }) {
  const meta = JOB_META[job.state];
  const due = job.next_run ? Date.parse(job.next_run) : null;
  return (
    <button aria-current={active || undefined} className={cn("relative grid w-full gap-1.5 border-b px-4 py-3 text-start outline-none motion-control focus-visible:bg-accent/60", active ? "bg-accent" : "hover:bg-accent/40")} onClick={onClick} type="button">
      {active && <span className="absolute inset-y-0 start-0 w-0.5 bg-brand" />}
      <span className="flex items-center gap-2">
        <span className="text-[11px] text-muted-foreground tabular-nums">#{job.id}</span>
        <span className="min-w-0 flex-1 truncate font-medium text-sm">{headline(job.prompt)}</span>
        <ChevronRightIcon className="size-3.5 shrink-0 text-muted-foreground" />
      </span>
      <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        <StatusBadge label={meta.label} size="sm" tone={meta.tone} />
        <span className="flex items-center gap-1">{job.every_s ? <RepeatIcon className="size-3" /> : <TimerIcon className="size-3" />}{cadence(job.every_s)}</span>
        {due && job.state === "active" && <span className="font-medium text-brand tabular-nums">{countdown(due - now)}</span>}
        {due && job.state === "paused" && <span className="tabular-nums">held at {dayClock.format(new Date(due))}</span>}
        <span className="ms-auto"><RunStrip byId={byId} ids={job.run_ids} /></span>
      </span>
    </button>
  );
}

function RunRow({ run, job, active, onClick }: { run: Run; job?: Job; active: boolean; onClick: () => void }) {
  const meta = RUN_META[run.status];
  return (
    <button aria-current={active || undefined} className={cn("relative grid w-full grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-0.5 border-b px-4 py-2.5 text-start outline-none motion-control focus-visible:bg-accent/60", active ? "bg-accent" : "hover:bg-accent/40")} onClick={onClick} type="button">
      {active && <span className="absolute inset-y-0 start-0 w-0.5 bg-brand" />}
      <span className="row-span-2 size-2 rounded-full" style={{ background: meta.color }} />
      <span className="truncate text-sm">
        <span className="tabular-nums">{dayClock.format(new Date(run.fired_at))}</span>
        <span className="text-muted-foreground"> · job {run.job_id}{job ? `, ${headline(job.prompt)}` : ""}</span>
      </span>
      <span className="text-end text-[11px] tabular-nums">{span(run.duration_s)}</span>
      <span className="truncate text-[11px] text-muted-foreground">
        {meta.label} · {run.tool_calls} tools{run.tool_errors ? ` (${run.tool_errors} failed)` : ""} · {tokens(run.tokens.input + run.tokens.output)} tokens
      </span>
      <span className="text-end text-[11px] text-muted-foreground tabular-nums">{run.priced ? usd(run.cost) : "no price"}</span>
    </button>
  );
}

/* ---------- details ---------- */

function Fact({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <div className="min-w-0 px-4 py-2.5">
      <dt className="text-[10px] text-muted-foreground" title={hint}>{label}</dt>
      <dd className="truncate text-sm tabular-nums">{children}</dd>
    </div>
  );
}

function Facts({ children, cols = 3 }: { children: React.ReactNode; cols?: 2 | 3 | 4 }) {
  return <dl className={cn("grid divide-x divide-y border-y [&>*:nth-child(1)]:border-t-0", { 2: "grid-cols-2", 3: "grid-cols-2 sm:grid-cols-3", 4: "grid-cols-2 sm:grid-cols-4" }[cols])}>{children}</dl>;
}

function When({ iso }: { iso: string | null }) {
  if (!iso) return <span className="text-muted-foreground">—</span>;
  return (
    <Tooltip>
      <TooltipTrigger render={<span className="cursor-default" />}>{dayClock.format(new Date(iso))}</TooltipTrigger>
      <TooltipPopup>{fullClock.format(new Date(iso))}</TooltipPopup>
    </Tooltip>
  );
}

function Heading({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2 px-4 pt-5 pb-2">
      <h3 className="font-heading font-semibold text-sm">{children}</h3>
      {action}
    </div>
  );
}

function JobDetail({ job, runs, now, openRun, reload, close }: { job: Job; runs: Run[]; now: number; openRun: (id: number) => void; reload: () => void; close: () => void }) {
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const meta = JOB_META[job.state];
  const live = job.state === "active" || job.state === "paused";
  const act = async (path: string, method: string, done: string) => {
    setBusy(true);
    try {
      await api(`/schedules/${job.id}${path}`, { method });
      toastManager.add({ title: done, type: "success" });
      reload();
    } catch (e) {
      toastManager.add({ title: "Could not change the job", description: e instanceof Error ? e.message : String(e), type: "error" });
    } finally {
      setBusy(false);
    }
  };
  const ok = runs.filter((r) => r.status === "done").length;
  const avg = runs.length ? runs.reduce((a, r) => a + r.duration_s, 0) / runs.length : 0;

  return (
    <article className="anim-rise">
      <header className="flex flex-wrap items-start justify-between gap-3 px-4 pt-4 pb-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground text-xs tabular-nums">Job #{job.id}</span>
            <StatusBadge label={meta.label} size="sm" tone={meta.tone} />
            <span className={cn("rounded-full border px-1.5 py-px text-[10px]", job.autonomy === "yolo" ? "border-warning/50 text-warning-foreground" : "text-muted-foreground")} title={job.autonomy === "yolo" ? "Runs act without asking" : "Runs may only read"}>
              {job.autonomy === "yolo" ? "acts without asking" : "read only"}
            </span>
          </div>
          <h2 className="mt-1.5 font-heading font-semibold text-lg leading-snug">{headline(job.prompt)}</h2>
        </div>
        {live && (
          <div className="flex shrink-0 gap-1.5">
            {job.state === "active" ? (
              <Button disabled={busy} onClick={() => act("/pause", "POST", "Paused")} size="sm" variant="outline"><PauseIcon />Pause</Button>
            ) : (
              <Button disabled={busy} onClick={() => act("/resume", "POST", "Resumed")} size="sm" variant="outline"><PlayIcon />Resume</Button>
            )}
            <Button disabled={busy} onClick={() => setConfirm(true)} size="sm" variant="destructive-outline"><XIcon />Cancel job</Button>
          </div>
        )}
      </header>

      <Facts>
        <Fact label="Repeats">{cadence(job.every_s)}</Fact>
        <Fact label={job.state === "paused" ? "Held at" : "Next run"}>
          {job.next_run ? (
            <span>
              <When iso={job.next_run} />
              {job.state === "active" && <span className="ms-1.5 text-brand text-xs">{countdown(Date.parse(job.next_run) - now)}</span>}
            </span>
          ) : (
            <span className="text-muted-foreground">none</span>
          )}
        </Fact>
        <Fact label="Last run"><When iso={job.last_run} /></Fact>
        <Fact label="Created"><When iso={job.created_at} /></Fact>
        <Fact label="Set by">
          {job.created_by ? (
            <Link className="inline-flex items-center gap-1 hover:underline" href={chatHref(job.created_by)} onClick={close}>
              <BotIcon className="size-3.5" />
              <span className="truncate">{job.created_by_title ?? `chat ${job.created_by}`}</span>
            </Link>
          ) : (
            <span className="inline-flex items-center gap-1"><UserIcon className="size-3.5" />you</span>
          )}
        </Fact>
        <Fact label={job.cancelled_at ? "Cancelled" : "Time zone"}>{job.cancelled_at ? <When iso={job.cancelled_at} /> : zone}</Fact>
        <Fact label="Runs">{job.runs}{job.runs ? <span className="text-muted-foreground"> · {ok} finished</span> : null}</Fact>
        <Fact label="Average length">{runs.length ? span(avg) : "—"}</Fact>
        <Fact label="Spent">{usd(job.cost)}<span className="text-muted-foreground"> · {tokens(job.tokens)} tokens</span></Fact>
      </Facts>

      <Heading>Prompt</Heading>
      <pre className="mx-4 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg border bg-muted/40 p-3 font-sans text-[13px] leading-relaxed">{job.prompt}</pre>

      {job.upcoming.length > 0 && (
        <>
          <Heading>{job.state === "paused" ? "Would fire (paused)" : "Coming up"}</Heading>
          <ol className="mx-4 grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-4">
            {job.upcoming.map((u, i) => (
              <li className={cn("bg-background px-3 py-2", job.state === "paused" && "opacity-50")} key={u}>
                <span className="block text-[10px] text-muted-foreground">{i === 0 ? countdown(Date.parse(u) - now) : `run +${i}`}</span>
                <span className="text-sm tabular-nums">{dayClock.format(new Date(u))}</span>
              </li>
            ))}
          </ol>
        </>
      )}

      <Heading>Runs ({runs.length})</Heading>
      {runs.length ? (
        <div className="border-t">
          {runs.map((r) => <RunRow active={false} key={r.session_id} onClick={() => openRun(r.session_id)} run={r} />)}
        </div>
      ) : (
        <p className="px-4 pb-6 text-muted-foreground text-sm">This job hasn&apos;t run yet.</p>
      )}
      <div className="h-6" />

      <ConfirmDialog
        confirmLabel="Cancel job"
        description="It won't run again. Past runs and their chats stay."
        destructive
        facts={[{ label: "Job", value: `#${job.id}` }, { label: "Repeats", value: cadence(job.every_s) }]}
        onConfirm={() => act("", "DELETE", "Job cancelled")}
        onOpenChange={setConfirm}
        open={confirm}
        title={`Cancel job #${job.id}?`}
      />
    </article>
  );
}

const STEP_ICON = { user: CornerDownRightIcon, assistant: MessageSquareTextIcon, tool: WrenchIcon, approval: HandIcon, error: AlertTriangleIcon } as const;

function Waterfall({ run }: { run: RunDetail }) {
  const [open, setOpen] = useState<number | null>(null);
  const total = Math.max(run.duration_s, 0.001);
  const steps = run.steps.filter((s) => s.kind !== "user");
  return (
    <ol className="border-t">
      {steps.map((s, i) => {
        const Icon = STEP_ICON[s.kind] ?? CircleDashedIcon;
        const dur = s.ms ? s.ms / 1000 : 0;
        const start = Math.max(0, s.offset_s - dur);
        const left = (start / total) * 100;
        const width = Math.max(0.8, (dur / total) * 100);
        const failed = s.kind === "error" || s.ok === false || s.state === "declined";
        const color = failed ? "var(--destructive)" : s.kind === "tool" ? "var(--brand)" : s.kind === "approval" ? "var(--warning)" : "var(--foreground)";
        const label = s.kind === "tool" ? s.name ?? "tool" : s.kind === "assistant" ? (s.content ? "said" : "thought") : s.kind === "approval" ? `approval ${s.state ?? "pending"}` : "error";
        const expandable = s.kind !== "assistant" || s.content.length > 0;
        return (
          <li className="border-b" key={s.id}>
            <button aria-expanded={open === s.id} className="grid w-full grid-cols-[1.25rem_minmax(7rem,11rem)_1fr_3.5rem] items-center gap-2 px-4 py-1.5 text-start text-xs outline-none hover:bg-accent/40 focus-visible:bg-accent/60 disabled:cursor-default" disabled={!expandable} onClick={() => setOpen(open === s.id ? null : s.id)} type="button">
              <Icon className="size-3.5 text-muted-foreground" style={failed ? { color } : undefined} />
              <span className={cn("truncate", s.kind === "tool" && "font-medium")}>
                <span className="me-1.5 text-[10px] text-muted-foreground tabular-nums">{i + 1}</span>
                {label}
              </span>
              <span className="relative h-3.5">
                <span className="absolute inset-y-[6px] inset-x-0 rounded-full bg-foreground/[0.06]" />
                {s.kind === "tool" ? (
                  <span className="absolute inset-y-0.5 rounded-sm" style={{ left: `${Math.min(left, 99.2)}%`, width: `${width}%`, background: color }} />
                ) : (
                  <span className="-translate-x-1/2 absolute inset-y-0 w-[2px] rounded-full" style={{ left: `${(s.offset_s / total) * 100}%`, background: color, opacity: 0.55 }} />
                )}
              </span>
              <span className="text-end text-[10px] text-muted-foreground tabular-nums">{s.ms ? span(dur) : `+${span(s.offset_s)}`}</span>
            </button>
            {open === s.id && (
              <div className="grid gap-2 bg-muted/30 px-4 py-3 ps-11 text-xs">
                <p className="text-[10px] text-muted-foreground">{fullClock.format(new Date(s.at))} · {span(s.offset_s)} into the run{s.ms ? ` · took ${span(dur)}` : ""}</p>
                {s.content && s.kind !== "tool" && <RichText className="text-[13px]" source={s.content} />}
                {s.kind === "tool" && s.content && <p className="font-medium">{s.content}</p>}
                {s.args && (
                  <div>
                    <p className="mb-1 text-[10px] text-muted-foreground">Input</p>
                    <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-md border bg-background p-2 text-[11px]">{s.args}</pre>
                  </div>
                )}
                {s.result && (
                  <div>
                    <p className="mb-1 text-[10px] text-muted-foreground">Result</p>
                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md border bg-background p-2 text-[11px]">{s.result}</pre>
                  </div>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function RunView({ id, live, back, job, close }: { id: number; live: number; back: (() => void) | null; job?: Job; close: () => void }) {
  const { data: run, error } = useApi<RunDetail>(`/schedules/runs/${id}`, { live });
  if (error) return <p className="p-6 text-destructive-foreground text-sm">Could not load this run: {error}</p>;
  if (!run) return <p className="p-6 text-muted-foreground text-sm">Loading run…</p>;
  const meta = RUN_META[run.status];
  const prompt = run.steps.find((s) => s.kind === "user");
  return (
    <article className="anim-rise" key={id}>
      <header className="flex flex-wrap items-start justify-between gap-3 px-4 pt-4 pb-3">
        <div className="min-w-0">
          {back && (
            <button className="mb-1.5 inline-flex items-center gap-1 rounded-sm text-muted-foreground text-xs outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={back} type="button">
              <ArrowLeftIcon className="size-3" />Job #{run.job_id}
            </button>
          )}
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground text-xs tabular-nums">Run of job #{run.job_id} · chat {run.session_id}</span>
            <StatusBadge label={meta.label} live={run.status === "running"} size="sm" tone={meta.tone} />
          </div>
          <h2 className="mt-1.5 font-heading font-semibold text-lg leading-snug">{fullClock.format(new Date(run.fired_at))}</h2>
          {job && <p className="mt-0.5 line-clamp-1 text-muted-foreground text-xs">{headline(job.prompt)}</p>}
        </div>
        <Button render={<Link href={chatHref(run.session_id)} onClick={close} />} size="sm" variant="outline">
          <ExternalLinkIcon />Open chat
        </Button>
      </header>

      <Facts cols={4}>
        <Fact label="Started"><When iso={run.fired_at} /></Fact>
        <Fact hint="When the scheduler was told to start it. It checks every few seconds." label="Late by">{run.late_s == null ? <span className="text-muted-foreground">not recorded</span> : span(run.late_s)}</Fact>
        <Fact label="Last activity"><When iso={run.ended_at} /></Fact>
        <Fact label="Length">{span(run.duration_s)}</Fact>
        <Fact label="Model calls">{run.model_calls}</Fact>
        <Fact label="Tokens in">{tokens(run.tokens.input)}<span className="text-muted-foreground"> · {run.tokens.input ? Math.round((run.tokens.cached / run.tokens.input) * 100) : 0}% cached</span></Fact>
        <Fact label="Tokens out">{tokens(run.tokens.output)}</Fact>
        <Fact label="Cost">{run.priced ? usd(run.cost) : <span className="text-muted-foreground">no price set</span>}</Fact>
        <Fact label="Tool calls">{run.tool_calls}{run.tool_errors ? <span className="text-destructive-foreground"> · {run.tool_errors} failed</span> : null}</Fact>
        <Fact label="Approvals">{run.approvals || "none"}</Fact>
        <Fact label="Delegated chats">{run.delegated || "none"}</Fact>
        <Fact label="Permission">{run.autonomy === "yolo" ? "acts without asking" : run.autonomy.replace("_", " ")}</Fact>
      </Facts>

      {(run.answer || run.error_text) && (
        <>
          <Heading>{run.error_text && run.status === "error" ? "What went wrong" : "EDITH's answer"}</Heading>
          <div className={cn("mx-4 rounded-lg border p-3 text-[13px]", run.status === "error" && "border-destructive/40")}>
            <RichText source={run.status === "error" && run.error_text ? run.error_text : run.answer} />
          </div>
        </>
      )}

      <Heading action={<span className="text-[10px] text-muted-foreground">bars are drawn to scale across the {span(run.duration_s)} run</span>}>Timeline</Heading>
      <Waterfall run={run} />

      {run.models.length > 0 && (
        <>
          <Heading>Models</Heading>
          <div className="mx-4 overflow-x-auto rounded-lg border">
            <table className="w-full text-xs tabular-nums">
              <thead className="text-[10px] text-muted-foreground">
                <tr className="border-b">
                  {["Model", "Calls", "In", "Cached", "Out", "Waiting", "Cost"].map((h, i) => <th className={cn("px-3 py-1.5 font-normal", i ? "text-end" : "text-start")} key={h}>{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {run.models.map((m) => (
                  <tr className="border-b last:border-0" key={m.model}>
                    <td className="px-3 py-1.5 font-medium">{m.model}</td>
                    <td className="px-3 py-1.5 text-end">{m.calls}</td>
                    <td className="px-3 py-1.5 text-end">{tokens(m.input)}</td>
                    <td className="px-3 py-1.5 text-end">{tokens(m.cached)}</td>
                    <td className="px-3 py-1.5 text-end">{tokens(m.output)}</td>
                    <td className="px-3 py-1.5 text-end">{span(m.latency_ms / 1000)}</td>
                    <td className="px-3 py-1.5 text-end">{run.priced ? usd(m.cost) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {run.tools.length > 0 && (
        <>
          <Heading>Tools used</Heading>
          <ul className="mx-4 flex flex-wrap gap-1.5">
            {run.tools.map((t) => (
              <li className="rounded-full border px-2 py-0.5 text-xs" key={t.name}>
                {t.name}<span className="ms-1 text-muted-foreground tabular-nums">×{t.count}</span>
              </li>
            ))}
          </ul>
        </>
      )}

      {prompt && (
        <>
          <Heading>Prompt it ran</Heading>
          <pre className="mx-4 max-h-56 overflow-auto whitespace-pre-wrap rounded-lg border bg-muted/40 p-3 font-sans text-[13px] leading-relaxed">{prompt.content}</pre>
        </>
      )}
      <div className="h-6" />
    </article>
  );
}

/* ---------- the modal ---------- */

type Tab = "scheduled" | "finished" | "runs";
type Pick = { job: number | null; run: number | null; fromJob: boolean };

function Board({ open, close }: { open: boolean; close: () => void }) {
  const { revision, connected } = useLiveUpdates();
  const { data, error, reload } = useApi<Overview>(open ? "/schedules" : null, { live: revision, pollMs: 30_000 });
  const now = useNow(1000, open);
  const [tab, setTab] = useState<Tab>("scheduled");
  const [pick, setPick] = useState<Pick>({ job: null, run: null, fromJob: false });

  const byId = useMemo(() => new Map((data?.runs ?? []).map((r) => [r.session_id, r])), [data]);
  const jobsById = useMemo(() => new Map((data?.jobs ?? []).map((j) => [j.id, j])), [data]);
  const scheduled = (data?.jobs ?? []).filter((j) => j.state === "active" || j.state === "paused").sort((a, b) => (a.state === b.state ? Date.parse(a.next_run ?? "") - Date.parse(b.next_run ?? "") : a.state === "active" ? -1 : 1));
  const finished = (data?.jobs ?? []).filter((j) => j.state === "done" || j.state === "cancelled");

  // open on something useful: the next job to fire, else the latest run
  useEffect(() => {
    if (!data || pick.job !== null || pick.run !== null) return;
    // picks a default once, after the data arrives
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (scheduled[0]) setPick({ job: scheduled[0].id, run: null, fromJob: false });
    else if (data.runs[0]) {
      setTab(finished.length ? "finished" : "runs");
      setPick({ job: data.runs[0].job_id, run: null, fromJob: false });
    }
  }, [data, pick, scheduled, finished.length]);

  const selectJob = (id: number) => {
    const j = jobsById.get(id);
    if (j) setTab(j.state === "active" || j.state === "paused" ? "scheduled" : "finished");
    setPick({ job: id, run: null, fromJob: false });
  };
  const selectRun = (id: number) => setPick({ job: byId.get(id)?.job_id ?? null, run: id, fromJob: false });

  const job = pick.job !== null ? jobsById.get(pick.job) : undefined;
  const list = tab === "scheduled" ? scheduled : finished;

  return (
    <>
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b px-5 py-3 pr-14">
        <div className="flex min-w-0 items-center gap-3">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-brand-soft text-brand"><CalendarClockIcon className="size-5" strokeWidth={1.6} /></span>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <DialogTitle className="font-heading font-semibold text-lg">Schedules</DialogTitle>
              <StatusBadge dot label={connected ? "Live" : "Reconnecting"} live={connected} size="sm" tone={connected ? "success" : "warning"} />
            </div>
            <DialogDescription className="truncate text-xs">What EDITH will do on her own, what she already did, and every detail of each run. Times in {zone}.</DialogDescription>
          </div>
        </div>
      </div>

      {error && !data ? (
        <p className="p-8 text-center text-destructive-foreground text-sm">Could not load schedules: {error}</p>
      ) : !data ? (
        <p className="p-8 text-center text-muted-foreground text-sm">Loading schedules…</p>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
          {/* the dial */}
          <aside className="flex shrink-0 flex-col gap-4 border-b lg:w-[22rem] lg:overflow-y-auto lg:border-e lg:border-b-0">
            <div className="px-5 pt-5"><Dial jobs={data.jobs} now={now} runs={data.runs} selectedRun={pick.run} selectJob={selectJob} selectRun={selectRun} /></div>
            <div className="px-4"><NextUp jobs={data.jobs} now={now} selectJob={selectJob} /></div>
            <div className="mt-auto"><Totals data={data} /></div>
          </aside>

          {/* the list */}
          <section className="flex min-h-0 shrink-0 flex-col border-b lg:w-[26rem] lg:border-e lg:border-b-0">
            <div className="border-b p-2">
              <SegmentedControl
                aria-label="Show"
                className="w-full"
                onValueChange={(v) => setTab(v as Tab)}
                options={[
                  { value: "scheduled", label: `Scheduled ${scheduled.length}` },
                  { value: "finished", label: `Finished ${finished.length}` },
                  { value: "runs", label: `All runs ${data.runs_total}` },
                ]}
                size="sm"
                value={tab}
              />
            </div>
            <div className="max-h-[28rem] min-h-0 flex-1 overflow-y-auto lg:max-h-none">
              {tab === "runs" ? (
                data.runs.length ? (
                  <>
                    {data.runs.map((r) => <RunRow active={pick.run === r.session_id} job={jobsById.get(r.job_id)} key={r.session_id} onClick={() => selectRun(r.session_id)} run={r} />)}
                    {data.runs_total > data.runs.length && <p className="px-4 py-3 text-center text-[11px] text-muted-foreground">Showing the newest {data.runs.length} of {data.runs_total} runs. Older runs are still in their chats.</p>}
                  </>
                ) : (
                  <Empty text="No runs yet. Each run shows up here with its timeline, tokens and cost." />
                )
              ) : list.length ? (
                list.map((j) => <JobRow active={pick.job === j.id && pick.run === null} byId={byId} job={j} key={j.id} now={now} onClick={() => selectJob(j.id)} />)
              ) : (
                <Empty text={tab === "scheduled" ? "Nothing is waiting to run. Ask EDITH to schedule something, like “tonight at 4am, check my LinkedIn messages and summarise them”." : "No finished or cancelled jobs yet."} />
              )}
            </div>
          </section>

          {/* the detail */}
          <section className="min-h-0 min-w-0 flex-1 lg:overflow-y-auto">
            {pick.run !== null ? (
              <RunView back={pick.fromJob && job ? () => setPick({ ...pick, run: null }) : null} close={close} id={pick.run} job={job} key={pick.run} live={revision} />
            ) : job ? (
              <JobDetail close={close} job={job} key={job.id} now={now} openRun={(id) => setPick({ job: job.id, run: id, fromJob: true })} reload={reload} runs={job.run_ids.map((id) => byId.get(id)).filter((r): r is Run => !!r)} />
            ) : (
              <Empty text="Pick a job or a run to see everything about it." />
            )}
          </section>
        </div>
      )}
    </>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center text-muted-foreground text-sm">
      <p className="max-w-xs">{text}</p>
    </div>
  );
}

export function Schedules() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={
            <button
              aria-label="Schedules"
              className={cn("flex size-7 items-center justify-center rounded-full border text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring", open && "bg-accent text-foreground")}
              onClick={() => setOpen(true)}
              type="button"
            />
          }
        >
          <CalendarIcon className="size-3.5" />
        </TooltipTrigger>
        <TooltipPopup>Schedules</TooltipPopup>
      </Tooltip>
      <Dialog onOpenChange={setOpen} open={open}>
        <DialogPopup className="h-[min(92dvh,64rem)] w-[min(96vw,100rem)] max-w-none overflow-hidden">
          {open && <Board close={() => setOpen(false)} open={open} />}
        </DialogPopup>
      </Dialog>
    </>
  );
}
