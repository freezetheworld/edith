"use client";

// The ticket inspector as a dock panel (docs/31 §14.8, §15.4): Overview (progress, criteria with their evidence, the last
// review, blockers and questions with an answer box, budget), Attempts (who, which model, how long, cost), Diff (the
// ticket branch against its base, the /agent DiffView) and Activity (the TicketEvent timeline).

import { CheckIcon, ChevronRightIcon, FileDiffIcon, GaugeIcon, HistoryIcon, TicketIcon, UsersIcon, XIcon } from "lucide-react";
import { useState } from "react";
import { SegmentedControl, StatusBadge } from "@/components/kit";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { formatCompact, formatUsd } from "@/lib/monitor";
import { answerTicket, type TicketDiff, type TicketInspector } from "@/lib/orchestra";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";
import { DiffView } from "../../agent/chat/steps";
import { ProgressBar } from "../board";
import { Sheet, type SheetTab } from "./spotlight";

const TABS = [
  { value: "overview", label: "Overview" },
  { value: "attempts", label: "Attempts" },
  { value: "diff", label: "Diff" },
  { value: "activity", label: "Activity" },
] as const;
type Tab = (typeof TABS)[number]["value"];

const TONE: Record<string, Tone> = { done: "success", approved: "success", in_review: "info", verifying: "info", in_progress: "info", running: "info", blocked: "warning", changes_requested: "danger", failed: "danger", stopped: "warning" };
const money = (usd: number | null | undefined) => (usd === null || usd === undefined ? "no price" : formatUsd(usd));
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "–");
const Heading = ({ children }: { children: React.ReactNode }) => <h3 className="mb-1.5 text-[0.65rem] text-muted-foreground uppercase tracking-wide">{children}</h3>;

function Answer({ ticketKey, onDone }: { ticketKey: string; onDone: () => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      await answerTicket(ticketKey, text.trim());
      setText("");
      onDone();
    } catch (error) {
      fail(error, "Could not send the answer");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="mt-1.5 flex gap-1.5"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <input
        aria-label="Answer"
        className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
        onChange={(event) => setText(event.target.value)}
        placeholder="Answer the agent…"
        value={text}
      />
      <Button disabled={busy || !text.trim()} size="xs" type="submit" variant="outline">Answer</Button>
    </form>
  );
}

function Overview({ data, reload }: { data: TicketInspector; reload: () => void }) {
  const t = data.ticket;
  const review = data.review as { verdict?: string; summary?: string; findings?: { severity?: string; text?: string; file?: string }[] };
  return (
    <div className="flex flex-col">
      <section className="border-b p-3">
        <p className="font-medium text-sm">{t.title}</p>
        <p className="mt-0.5 text-[10px] text-muted-foreground">{t.kind} · {t.size} · {t.points} points · by {t.created_by}{t.branch ? ` · ${t.branch}` : ""}</p>
        {t.description && <p className="mt-2 whitespace-pre-wrap text-[11px] text-muted-foreground">{t.description}</p>}
        <ProgressBar className="mt-2" progress={t.progress} />
        <dl className="mt-1.5 grid grid-cols-3 gap-2 text-[10px] text-muted-foreground tabular-nums">
          <div><dt>Work</dt><dd className="text-foreground">{t.progress.work}/50</dd></div>
          <div><dt>Verified</dt><dd className="text-foreground">{t.progress.verified}/35</dd></div>
          <div><dt>Reviewed</dt><dd className="text-foreground">{t.progress.reviewed}/15</dd></div>
        </dl>
        {t.owns.length > 0 && <p className="mt-2 truncate font-mono text-[10px] text-muted-foreground" title={t.owns.join(", ")}>owns {t.owns.join(", ")}</p>}
      </section>

      <section className="border-b p-3">
        <Heading>Acceptance criteria</Heading>
        <ul className="flex flex-col gap-1">
          {data.criteria.map((c) => {
            const r = c.result;
            return (
              <li key={c.id}>
                <details className="group rounded-md border">
                  <summary className="flex cursor-pointer items-center gap-1.5 px-2 py-1 text-xs">
                    {r?.passed === true ? <CheckIcon className="size-3.5 shrink-0 text-success-foreground" /> : r?.passed === false ? <XIcon className="size-3.5 shrink-0 text-destructive-foreground" /> : <span className="size-3.5 shrink-0 rounded-full border" />}
                    <span className="min-w-0 flex-1">{c.text}</span>
                    <span className="shrink-0 text-[10px] text-muted-foreground">{c.check}</span>
                    <ChevronRightIcon className="size-3 shrink-0 text-muted-foreground group-open:rotate-90" />
                  </summary>
                  <div className="flex flex-col gap-1 border-t px-2 py-1.5 text-[10px] text-muted-foreground">
                    {c.run && <code className="font-mono">$ {c.run}</code>}
                    {r ? (
                      <>
                        <span className="tabular-nums">exit {r.exit ?? "–"} · {r.ms ?? 0} ms</span>
                        {r.tail && <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted p-1.5 font-mono">{r.tail}</pre>}
                      </>
                    ) : (
                      <span>Not checked yet.</span>
                    )}
                  </div>
                </details>
              </li>
            );
          })}
        </ul>
      </section>

      {review.verdict && (
        <section className="border-b p-3">
          <Heading>Last review</Heading>
          <StatusBadge label={review.verdict.replaceAll("_", " ")} size="sm" tone={review.verdict === "approve" ? "success" : "danger"} />
          {review.summary && <p className="mt-1.5 text-[11px] text-muted-foreground">{review.summary}</p>}
          {(review.findings ?? []).length > 0 && (
            <ul className="mt-1.5 flex flex-col gap-1">
              {(review.findings ?? []).map((f, i) => (
                <li className="text-[11px]" key={i}>
                  <span className={cn("me-1.5 rounded border px-1 text-[9px]", f.severity === "high" || f.severity === "blocker" ? "border-destructive/50 text-destructive-foreground" : "text-muted-foreground")}>{f.severity ?? "note"}</span>
                  {f.file && <code className="me-1 font-mono text-[10px] text-muted-foreground">{f.file}</code>}
                  {f.text}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {data.blockers.length > 0 && (
        <section className="border-b p-3">
          <Heading>Blockers and questions</Heading>
          <ul className="flex flex-col gap-2">
            {data.blockers.map((b) => (
              <li className="text-[11px]" key={b.id}>
                <span className="text-muted-foreground">{b.kind} · {b.actor} · {when(b.at)}</span>
                <p>{b.text}</p>
                {b.answered_at ? <span className="text-[10px] text-success-foreground">answered {when(b.answered_at)}</span> : <Answer onDone={reload} ticketKey={t.key} />}
              </li>
            ))}
          </ul>
        </section>
      )}

      {data.budget && (
        <section className="p-3">
          <Heading>Budget</Heading>
          <span className="flex items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
            <span>{Math.round(data.budget.elapsed_s / 60)} of {data.budget.minutes} min</span>
            <span>{formatCompact(data.budget.tokens_used)} tok</span>
            <span className="ms-auto">{Math.round(data.budget.burn * 100)}%</span>
          </span>
          <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-muted">
            <span className="block h-full rounded-full bg-brand" style={{ width: `${Math.min(100, data.budget.burn * 100)}%` }} />
          </span>
        </section>
      )}
    </div>
  );
}

function Attempts({ data, onAgent }: { data: TicketInspector; onAgent: (agent: string) => void }) {
  if (!data.attempts.length) return <p className="px-6 py-8 text-center text-muted-foreground text-xs">No attempt yet.</p>;
  return (
    <ul className="flex flex-col gap-1.5 p-2">
      {data.attempts.map((a) => (
        <li className="flex flex-col gap-1 rounded-lg border px-2.5 py-2 text-[11px]" key={a.task_id}>
          <span className="flex items-center gap-2">
            <button className="font-medium hover:underline" onClick={() => onAgent(a.agent)} type="button">{a.agent}</button>
            <span className="rounded border px-1 text-[9px] text-muted-foreground">{a.role}</span>
            <StatusBadge className="ms-auto" label={a.status} live={a.status === "running"} size="sm" tone={TONE[a.status] ?? "neutral"} />
          </span>
          <code className="truncate font-mono text-[10px] text-muted-foreground">{a.model || "no model call yet"}</code>
          <span className="flex gap-2 text-[10px] text-muted-foreground tabular-nums">
            <span>{when(a.started_at)}</span>
            {a.duration_s !== null && <span>{Math.round(a.duration_s)} s</span>}
            <span>{formatCompact(a.tokens.prompt + a.tokens.completion)} tok</span>
            {a.commit && <code className="font-mono">{a.commit.slice(0, 7)}</code>}
            <span className="ms-auto">{money(a.cost_usd)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Diff({ ticketKey, live }: { ticketKey: string; live: number }) {
  const diff = useApi<TicketDiff>(`/orchestra/tickets/${encodeURIComponent(ticketKey)}/diff`, { live });
  if (diff.error) return <p className="px-3 py-2 text-[11px] text-destructive-foreground">{diff.error}</p>;
  if (!diff.data) return <p className="px-3 py-2 text-[11px] text-muted-foreground">Loading the diff…</p>;
  if (!diff.data.patch) return <p className="px-6 py-8 text-center text-muted-foreground text-xs">No commits on this ticket&apos;s branch yet.</p>;
  return (
    <div className="flex flex-col gap-2 p-2">
      {diff.data.stat && <pre className="overflow-x-auto rounded bg-muted p-2 font-mono text-[10px] text-muted-foreground">{diff.data.stat}</pre>}
      <DiffView text={diff.data.patch} />
    </div>
  );
}

function Activity({ data }: { data: TicketInspector }) {
  return (
    <ol className="relative flex flex-col gap-1.5 p-3 before:absolute before:start-[1.05rem] before:top-4 before:bottom-4 before:w-px before:bg-border">
      {[...data.activity].reverse().map((e) => {
        const detail = Object.entries(e.data)
          .filter(([, v]) => typeof v === "string" || typeof v === "number")
          .map(([k, v]) => `${k}: ${v}`)
          .join(" · ");
        return (
          <li className="relative ps-6 text-[11px]" key={e.id}>
            <span className="absolute start-1.5 top-1 size-2 rounded-full border bg-card" />
            <span className="flex gap-2">
              <span className="font-medium">{e.kind.replaceAll("_", " ")}</span>
              <span className="text-muted-foreground">{e.actor}</span>
              <span className="ms-auto text-[10px] text-muted-foreground tabular-nums">{when(e.at)}</span>
            </span>
            {detail && <p className="truncate text-[10px] text-muted-foreground" title={detail}>{detail}</p>}
          </li>
        );
      })}
    </ol>
  );
}

/** The ticket as a side sheet over the viewport (spotlight.tsx's frame): its tabs are the sheet's tabs. */
export function TicketSheet({ ticketKey, live, onAgent, onClose }: { ticketKey: string; live: number; onAgent: (agent: string) => void; onClose: () => void }) {
  const [tab, setTab] = useState<Tab>("overview");
  const inspector = useApi<TicketInspector>(`/orchestra/tickets/${encodeURIComponent(ticketKey)}/inspector`, { live });
  const data = inspector.data?.ticket.key === ticketKey ? inspector.data : null;
  const icons: Record<Tab, React.ReactNode> = {
    overview: <GaugeIcon className="size-3.5" />,
    attempts: <UsersIcon className="size-3.5" />,
    diff: <FileDiffIcon className="size-3.5" />,
    activity: <HistoryIcon className="size-3.5" />,
  };
  const tabs: SheetTab<Tab>[] = TABS.map((t) => ({
    id: t.value,
    label: t.label,
    icon: icons[t.value],
    count: t.value === "attempts" ? data?.attempts.length || undefined : t.value === "activity" ? data?.activity.length || undefined : undefined,
    live: t.value === "attempts" && Boolean(data?.attempts.some((a) => a.status === "running")),
  }));
  return (
    <Sheet
      header={
        <>
          <span className="flex size-8 shrink-0 items-center justify-center rounded-lg border text-muted-foreground">
            <TicketIcon className="size-4" />
          </span>
          <span className="flex min-w-0 flex-col">
            <h2 className="font-heading font-semibold text-base leading-tight">
              <span className="font-mono">{ticketKey}</span> {data ? <span className="font-normal">{data.ticket.title}</span> : null}
            </h2>
            {data && <span className="text-[11px] text-muted-foreground">{data.ticket.kind} · {data.ticket.size} · {data.ticket.points} points{data.ticket.branch ? ` · ${data.ticket.branch}` : ""}</span>}
          </span>
          {data && <StatusBadge label={data.ticket.state.replaceAll("_", " ")} size="sm" tone={TONE[data.ticket.state] ?? "neutral"} />}
          {data && <ProgressBar className="ms-auto w-40" progress={data.ticket.progress} />}
        </>
      }
      label={`${ticketKey} ticket`}
      onClose={onClose}
      onTab={setTab}
      tab={tab}
      tabs={tabs}
    >
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {inspector.error ? (
          <p className="px-3 py-2 text-[11px] text-destructive-foreground">{inspector.error}</p>
        ) : !data ? (
          <p className="px-3 py-2 text-[11px] text-muted-foreground">Loading {ticketKey}…</p>
        ) : tab === "overview" ? (
          <Overview data={data} reload={inspector.reload} />
        ) : tab === "attempts" ? (
          <Attempts data={data} onAgent={onAgent} />
        ) : tab === "diff" ? (
          <Diff live={live} ticketKey={ticketKey} />
        ) : (
          <Activity data={data} />
        )}
      </div>
    </Sheet>
  );
}

export function TicketPanel({ ticketKey, live, onAgent }: { ticketKey: string; live: number; onAgent: (agent: string) => void }) {
  const [tab, setTab] = useState<Tab>("overview");
  const inspector = useApi<TicketInspector>(`/orchestra/tickets/${encodeURIComponent(ticketKey)}/inspector`, { live });
  const data = inspector.data?.ticket.key === ticketKey ? inspector.data : null;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center gap-2 border-b px-2 py-1.5">
        <SegmentedControl aria-label="Ticket view" onValueChange={setTab} options={TABS} size="sm" value={tab} />
        {data && <StatusBadge className="ms-auto" label={data.ticket.state.replaceAll("_", " ")} size="sm" tone={TONE[data.ticket.state] ?? "neutral"} />}
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {inspector.error ? (
          <p className="px-3 py-2 text-[11px] text-destructive-foreground">{inspector.error}</p>
        ) : !data ? (
          <p className="px-3 py-2 text-[11px] text-muted-foreground">Loading {ticketKey}…</p>
        ) : tab === "overview" ? (
          <Overview data={data} reload={inspector.reload} />
        ) : tab === "attempts" ? (
          <Attempts data={data} onAgent={onAgent} />
        ) : tab === "diff" ? (
          <Diff live={live} ticketKey={ticketKey} />
        ) : (
          <Activity data={data} />
        )}
      </div>
    </div>
  );
}
