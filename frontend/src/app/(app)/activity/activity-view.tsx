"use client";

// Everything EDITH changed about herself on her own (memories, skills, packs, lessons), newest first, with what it was
// before and a way back. She does these without asking, so this page is where the owner sees and undoes them.

import { ChevronDownIcon, Undo2Icon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { EmptyState, Timestamp } from "@/components/kit";
import { fail, LoadError, notify, PageHeader, PageShell } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { chatHref } from "@/lib/nav";
import { cn } from "@/lib/utils";

type Entry = {
  id: number;
  at: string;
  kind: string;
  action: string;
  subject: string;
  title: string;
  before: string | null;
  after: string | null;
  reason: string;
  session_id: number | null;
  chat_title: string | null;
  origin: string;
  undone_at: string | null;
  can_undo: boolean;
};
type Digest = { kind: string; action: string; count: number }[];

const KINDS = [
  { id: "", label: "Everything" },
  { id: "memory", label: "Memory" },
  { id: "skill", label: "Skills" },
  { id: "pack", label: "Packs" },
  { id: "lesson", label: "Lessons" },
  { id: "vault", label: "Notes" },
] as const;
const KIND_LABEL: Record<string, string> = { memory: "Memory", skill: "Skill", pack: "Pack", lesson: "Lesson", vault: "Note" };
const ACTION_LABEL: Record<string, string> = {
  added: "saved", replaced: "rewrote", forgot: "forgot", wrote: "updated", removed: "removed", grew: "grew", trial: "put on trial", kept: "kept", retired: "retired",
};
const ORIGIN_LABEL: Record<string, string> = { agent: "in a chat", growth: "growth loop", learning: "learning", schedule: "scheduled job" };

function summarize(digest: Digest): string {
  const by = new Map<string, number>();
  for (const d of digest) by.set(`${ACTION_LABEL[d.action] ?? d.action} ${d.count} ${(KIND_LABEL[d.kind] ?? d.kind).toLowerCase()}${d.count === 1 ? "" : "s"}`, d.count);
  return [...by.keys()].join(", ");
}

/** A small line diff: what was removed and what was added, enough to see what changed in a note or a memory. */
function Diff({ before, after }: { before: string | null; after: string | null }) {
  const a = (before ?? "").split("\n");
  const b = (after ?? "").split("\n");
  const kept = new Set(a.filter((l) => b.includes(l)));
  const lines = [...a.filter((l) => !kept.has(l)).map((l) => ["-", l] as const), ...b.filter((l) => !kept.has(l)).map((l) => ["+", l] as const)];
  if (!lines.length) return <p className="text-muted-foreground text-xs">No text change.</p>;
  return (
    <pre className="max-h-72 overflow-auto rounded-lg border bg-background p-2 font-mono text-[0.7rem] leading-relaxed">
      {lines.slice(0, 200).map(([sign, line], i) => (
        <div className={sign === "-" ? "text-destructive-foreground" : "text-brand"} key={i}>{sign} {line || " "}</div>
      ))}
    </pre>
  );
}

function Row({ entry, onUndone }: { entry: Entry; onUndone: () => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const hasDiff = entry.before !== null || (entry.after !== null && entry.after !== entry.title);
  const undo = async () => {
    setBusy(true);
    try {
      const res = await api<{ message: string }>(`/activity/${entry.id}/undo`, { method: "POST" });
      notify(res.message);
      onUndone();
    } catch (error) {
      fail(error, "Could not undo");
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className={cn("flex flex-col gap-2 px-4 py-3", entry.undone_at && "opacity-60")}>
      <div className="flex items-start gap-3">
        <span className="mt-0.5 w-16 shrink-0 rounded bg-muted px-1.5 py-0.5 text-center text-[0.65rem] text-muted-foreground">{KIND_LABEL[entry.kind] ?? entry.kind}</span>
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="text-sm [overflow-wrap:anywhere]">
            <span className="text-muted-foreground">{ACTION_LABEL[entry.action] ?? entry.action} · </span>
            {entry.title}
            {entry.undone_at && <span className="ms-2 text-muted-foreground text-xs">(undone)</span>}
          </span>
          {entry.reason && <span className="text-muted-foreground text-xs [overflow-wrap:anywhere]">{entry.reason}</span>}
          <span className="text-muted-foreground text-xs">
            <Timestamp iso={entry.at} /> · {ORIGIN_LABEL[entry.origin] ?? entry.origin}
            {entry.session_id && (
              <>
                {" · "}
                <Link className="text-brand underline-offset-2 hover:underline" href={chatHref(entry.session_id)}>{entry.chat_title ?? `Chat ${entry.session_id}`}</Link>
              </>
            )}
          </span>
        </div>
        {hasDiff && (
          <Button aria-expanded={open} aria-label="Show what changed" onClick={() => setOpen(!open)} size="icon-sm" variant="ghost">
            <ChevronDownIcon className={cn("motion-control", open && "rotate-180")} />
          </Button>
        )}
        {entry.can_undo && (
          <Button disabled={busy} onClick={() => void undo()} size="sm" variant="outline"><Undo2Icon /> Undo</Button>
        )}
      </div>
      {open && <div className="ms-19"><Diff after={entry.after} before={entry.before} /></div>}
    </li>
  );
}

export function ActivityView() {
  const [kind, setKind] = useState<string>("");
  const feed = useApi<Entry[]>(`/activity?limit=100${kind ? `&kind=${kind}` : ""}`, { pollMs: 15000 });
  const digest = useApi<Digest>("/activity/digest", { pollMs: 60000 });
  const reload = () => {
    feed.reload();
    digest.reload();
  };
  const today = digest.data?.length ? summarize(digest.data) : "";
  return (
    <PageShell>
      <PageHeader description="What EDITH changed about herself on her own: memories she saved, skills and packs she wrote or grew, lessons she tried, kept or retired. Each shows what it was before; undo puts it back." title="Activity" />
      <p className="rounded-lg border bg-card px-4 py-3 text-sm">
        <span className="text-muted-foreground">Last 24 hours: </span>
        {digest.data ? today || "nothing changed." : "…"}
      </p>
      <span className="flex flex-wrap gap-1" role="group" aria-label="Kind">
        {KINDS.map((k) => (
          <Button aria-pressed={kind === k.id} key={k.id} onClick={() => setKind(k.id)} size="xs" variant={kind === k.id ? "secondary" : "ghost"}>{k.label}</Button>
        ))}
      </span>
      {feed.error && <LoadError message={feed.error} onRetry={feed.reload} title="Activity unavailable" />}
      {!feed.data && !feed.error && <Skeleton className="h-64" />}
      {feed.data?.length === 0 && <EmptyState description="When EDITH saves a memory, writes a skill, grows a pack or changes a lesson by herself, it shows up here." title="Nothing yet" />}
      {!!feed.data?.length && (
        <ul className="flex flex-col divide-y rounded-xl border bg-card">
          {feed.data.map((e) => <Row entry={e} key={e.id} onUndone={reload} />)}
        </ul>
      )}
    </PageShell>
  );
}
