"use client";

import Link from "next/link";
import { PencilIcon, SearchIcon, Trash2Icon } from "lucide-react";
import { useState } from "react";
import { EmptyState, Timestamp } from "@/components/kit";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";

type Summary = Record<"owner" | "environment", { used: number; budget: number; count: number }>;
function Budget({ label, part }: { label: string; part?: { used: number; budget: number; count: number } }) {
  if (!part) return null;
  const pct = Math.min(100, Math.round((part.used / part.budget) * 100));
  return (
    <div className="flex min-w-48 flex-1 flex-col gap-1 rounded-lg border bg-card p-3">
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium">{label}</span>
        <span className="text-muted-foreground tabular-nums">{part.count} {part.count === 1 ? "entry" : "entries"} · {pct}%</span>
      </div>
      <div aria-label={`${label}: ${pct}% full`} className="h-1.5 overflow-hidden rounded-full bg-muted" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
        <div className={pct >= 90 ? "h-full bg-warning" : "h-full bg-brand"} style={{ width: `${pct}%` }} />
      </div>
      <span className="text-muted-foreground text-[0.7rem] tabular-nums">{part.used.toLocaleString()} of {part.budget.toLocaleString()} characters</span>
    </div>
  );
}

type Memory = { id: number; text: string; kind: string; scope: "owner" | "environment"; source: string; created_at: string };

export function MemoryView() {
  return (
    <div className="flex flex-col gap-10">
      <Memories />
      <Charter />
    </div>
  );
}

function Charter() {
  const charter = useApi<{ text: string }>("/vault/charter");
  const [text, setText] = useState<string | null>(null);
  const value = text ?? charter.data?.text ?? "";
  const dirty = text !== null && text !== charter.data?.text;
  const save = async () => {
    try {
      await api("/vault/charter", { method: "PUT", body: { text: value } });
      setText(null);
      charter.reload();
      notify("Charter saved");
    } catch (error) {
      fail(error, "Could not save the charter");
    }
  };
  return (
    <section className="flex flex-col gap-3">
      <div>
        <h2 className="font-heading font-semibold text-xl">Charter</h2>
        <p className="max-w-xl text-muted-foreground text-sm">The agent reads this at the start of every conversation: who it serves, what matters, how it should behave. It is a plain markdown file (<code>vault/CHARTER.md</code>) meant to be handed on with the agent.</p>
      </div>
      {charter.error && <LoadError message={charter.error} onRetry={charter.reload} title="Charter unavailable" />}
      <Textarea aria-label="Charter" className="min-h-72 font-mono text-xs" onChange={(event) => setText(event.target.value)} value={value} />
      <div className="flex gap-2">
        <Button disabled={!dirty} onClick={() => void save()}>
          Save charter
        </Button>
        {dirty && (
          <Button onClick={() => setText(null)} variant="outline">
            Discard changes
          </Button>
        )}
      </div>
    </section>
  );
}

const SCOPES = [
  { id: "all", label: "All" },
  { id: "owner", label: "About you" },
  { id: "environment", label: "Environment" },
] as const;
const SCOPE_LABEL = { owner: "About you", environment: "Environment" } as const;

function Memories() {
  const memories = useApi<Memory[]>("/memories");
  const summary = useApi<Summary>("/memories/summary");
  const reloadBoth = () => {
    memories.reload();
    summary.reload();
  };
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<(typeof SCOPES)[number]["id"]>("all");
  const [newScope, setNewScope] = useState<"owner" | "environment">("owner");
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const shown = (memories.data ?? []).filter((m) => (scope === "all" || m.scope === scope) && m.text.toLowerCase().includes(query.trim().toLowerCase()));
  const add = async () => {
    if (!draft.trim()) return;
    try {
      await api("/memories", { method: "POST", body: { text: draft, scope: newScope } });
      setDraft("");
      reloadBoth();
    } catch (error) {
      fail(error);
    }
  };
  const remove = async (memory: Memory) => {
    try {
      await api(`/memories/${memory.id}`, { method: "DELETE" });
      reloadBoth();
    } catch (error) {
      fail(error);
    }
  };
  const saveEdit = async () => {
    if (!editing?.text.trim()) return;
    try {
      await api(`/memories/${editing.id}`, { method: "PATCH", body: { text: editing.text } });
      setEditing(null);
      reloadBoth();
    } catch (error) {
      fail(error);
    }
  };
  return (
    <section className="flex flex-col gap-3">
      <div>
        <h2 className="font-heading font-semibold text-xl">Memory</h2>
        <p className="max-w-xl text-muted-foreground text-sm">The few facts the agent carries into every chat, in every mode: about you (who you are, what you like, your people) and about this setup. Each part has a small budget, so the agent merges entries instead of piling them up; know-how for one kind of task goes in <Link className="text-brand underline-offset-2 hover:underline" href="/settings/modes" replace>skills</Link> instead. In chat: /remember, /memory, /forget.</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Budget label="About you" part={summary.data?.owner} />
        <Budget label="Environment" part={summary.data?.environment} />
      </div>
      <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); void add(); }}>
        <select aria-label="Where it goes" className="h-9 rounded-md border bg-background px-2 text-sm" onChange={(e) => setNewScope(e.target.value as "owner" | "environment")} value={newScope}>
          <option value="owner">About you</option>
          <option value="environment">Environment</option>
        </select>
        <Input aria-label="New memory" onChange={(event) => setDraft(event.target.value)} placeholder="e.g. My brother Karim handles the family finances" value={draft} />
        <Button disabled={!draft.trim()} type="submit">Remember</Button>
      </form>
      {(memories.data?.length ?? 0) > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <label className="relative">
            <SearchIcon className="pointer-events-none absolute start-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input aria-label="Search memories" className="h-8 w-56 rounded-lg border bg-background ps-7 pe-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring" onChange={(e) => setQuery(e.target.value)} placeholder="Search memories" value={query} />
          </label>
          <span className="flex gap-1" role="group" aria-label="Part of memory">
            {SCOPES.map((k) => (
              <Button aria-pressed={scope === k.id} key={k.id} onClick={() => setScope(k.id)} size="xs" variant={scope === k.id ? "secondary" : "ghost"}>{k.label}</Button>
            ))}
          </span>
        </div>
      )}
      {memories.error && <LoadError message={memories.error} onRetry={memories.reload} title="Memories unavailable" />}
      {memories.data?.length === 0 && <EmptyState description="Tell the agent “remember that…”, type /remember in chat, or add one above." title="Nothing remembered yet" />}
      {memories.data && memories.data.length > 0 && shown.length === 0 && <p className="text-muted-foreground text-sm">No memories match.</p>}
      <ul className="flex flex-col divide-y rounded-xl border bg-card empty:hidden">
        {shown.map((memory, i) => (
          <li className="anim-rise flex items-start gap-3 px-4 py-3" key={memory.id} style={{ "--d": `${Math.min(i, 10) * 35}ms` } as React.CSSProperties}>
            <div className="flex min-w-0 flex-1 flex-col gap-0.5">
              {editing?.id === memory.id ? (
                <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void saveEdit(); }}>
                  <Input aria-label="Edit memory" autoFocus onChange={(e) => setEditing({ id: memory.id, text: e.target.value })} value={editing.text} />
                  <Button type="submit" size="sm">Save</Button>
                  <Button onClick={() => setEditing(null)} size="sm" type="button" variant="ghost">Cancel</Button>
                </form>
              ) : (
                <span className="text-sm">{memory.text}</span>
              )}
              <span className="text-muted-foreground text-xs">{SCOPE_LABEL[memory.scope] ?? memory.scope} · {memory.kind} · saved by {memory.source === "agent" ? "the agent" : "you"} · <Timestamp iso={memory.created_at} /></span>
            </div>
            <Button aria-label="Edit this memory" onClick={() => setEditing({ id: memory.id, text: memory.text })} size="icon-sm" variant="ghost"><PencilIcon /></Button>
            <Button aria-label="Forget this" onClick={() => void remove(memory)} size="icon-sm" variant="ghost"><Trash2Icon /></Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
