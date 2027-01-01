"use client";

// Modes are who EDITH is for a kind of work (instructions, packs, thinking, autonomy); skills are the packs and playbooks
// a mode starts with or may unlock. This page shows both side by side, so you can see which mode can use which skill.

import { BrainIcon, PencilIcon, PlusIcon } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { EmptyState } from "@/components/kit";
import { LoadError } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ModesDialog } from "@/app/(app)/agent/modes/modes-dialog";
import { fromApi } from "@/app/(app)/agent/modes/modes";
import { useApi } from "@/hooks/use-api";
import type { AgentMode, AgentPack } from "@/lib/agent";
import { cn } from "@/lib/utils";

const SOURCE: Record<AgentPack["source"], string> = { builtin: "Built in", vault: "Vault pack", skill: "Playbook", mcp: "MCP" };
const THINKING: Record<string, string> = { "": "Model default", off: "Off", on: "On", low: "Low", medium: "Medium", high: "High" };
const AUTONOMY: Record<string, string> = { read_only: "Read only", ask: "Asks before acting", yolo: "Acts without asking" };

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex flex-col">
      <span className="text-[0.65rem] text-muted-foreground uppercase tracking-wide">{label}</span>
      <span className="text-xs">{value}</span>
    </div>
  );
}

function ModeCard({ mode, onEdit }: { mode: AgentMode; onEdit: () => void }) {
  return (
    <li className="flex flex-col gap-3 rounded-xl border bg-card p-4">
      <div className="flex items-start gap-3">
        <span aria-hidden className="text-xl leading-none">{mode.emoji}</span>
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-sm">{mode.name}</span>
            {mode.is_default && <span className="rounded bg-brand-soft px-1.5 py-0.5 text-[0.65rem] text-brand">Default</span>}
            {mode.is_builtin && <span className="rounded bg-muted px-1.5 py-0.5 text-[0.65rem] text-muted-foreground">Built in</span>}
          </span>
          <span className="text-muted-foreground text-xs leading-relaxed">{mode.description}</span>
        </div>
        <Button aria-label={`Edit ${mode.name}`} onClick={onEdit} size="icon-sm" variant="ghost"><PencilIcon /></Button>
      </div>
      <div className="grid grid-cols-2 gap-3 border-t pt-3 sm:grid-cols-4">
        <Fact label="Thinking" value={THINKING[mode.reasoning_default] ?? mode.reasoning_default} />
        <Fact label="Autonomy" value={AUTONOMY[mode.autonomy_default] ?? mode.autonomy_default} />
        <Fact label="Steps" value={mode.max_steps ? `up to ${mode.max_steps}` : "No limit"} />
        <Fact label="Tools" value={mode.tools_count} />
      </div>
      {mode.instructions.trim() && <p className="line-clamp-3 whitespace-pre-line rounded-lg bg-muted/50 p-2 text-muted-foreground text-xs">{mode.instructions}</p>}
      <div className="flex flex-wrap gap-1">
        {mode.packs_start.map((p) => <span className="rounded-md bg-brand-soft px-1.5 py-0.5 text-[0.7rem] text-brand" key={p} title="Loaded at the start of every chat">{p}</span>)}
        {mode.packs_allowed.filter((p) => !mode.packs_start.includes(p)).map((p) => <span className="rounded-md bg-muted px-1.5 py-0.5 text-[0.7rem] text-muted-foreground" key={p} title="Unlocked when the task needs it">{p}</span>)}
      </div>
    </li>
  );
}

export function ModesView() {
  const modes = useApi<AgentMode[]>("/agent/modes");
  const packs = useApi<AgentPack[]>("/agent/packs");
  const [editing, setEditing] = useState<number | null>(null);
  const drafts = useMemo(() => (modes.data ?? []).map(fromApi), [modes.data]);

  const skills = (packs.data ?? []).map((pack) => ({
    pack,
    starts: (modes.data ?? []).filter((m) => m.packs_start.includes(pack.name)),
    // A playbook (no tools) is offered to every mode: modes read know-how freely, only tools are gated per mode.
    allows: (modes.data ?? []).filter((m) => !m.packs_start.includes(pack.name) && (pack.tools.length === 0 || m.packs_allowed.includes(pack.name))),
  }));
  const groups = (["builtin", "vault", "skill", "mcp"] as const).map((source) => ({ source, rows: skills.filter((s) => s.pack.source === source) })).filter((g) => g.rows.length > 0);

  return (
    <div className="flex flex-col gap-10">
      <section className="flex flex-col gap-3">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="font-heading font-semibold text-xl">Modes</h2>
            <p className="max-w-2xl text-muted-foreground text-sm">Who EDITH is for a kind of work: her instructions, the skills she starts with and may unlock, how hard she thinks and how much she does without asking. Auto mode in a chat picks one per task.</p>
          </div>
          <Button onClick={() => setEditing(0)} variant="outline"><PlusIcon /> Open the mode editor</Button>
        </div>
        <p className="flex max-w-2xl items-start gap-2 rounded-lg border bg-muted/30 p-3 text-muted-foreground text-xs">
          <BrainIcon className="mt-0.5 size-3.5 shrink-0" />
          <span>All modes share one memory (about you, and about this setup), so switching mode never loses what EDITH knows. What a mode adds is its instructions and skills. <Link className="text-brand underline-offset-2 hover:underline" href="/settings/memory">See the memory</Link>.</span>
        </p>
        {modes.error && <LoadError message={modes.error} onRetry={modes.reload} title="Modes unavailable" />}
        {!modes.data && !modes.error && <Skeleton className="h-48" />}
        <ul className="grid items-start gap-3 lg:grid-cols-2 2xl:grid-cols-3">
          {(modes.data ?? []).map((m) => <ModeCard key={m.id} mode={m} onEdit={() => setEditing(m.id)} />)}
        </ul>
      </section>

      <section className="flex flex-col gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">Skills</h2>
          <p className="max-w-2xl text-muted-foreground text-sm">Packs of tools and know-how. A mode either <span className="text-brand">starts</span> with a skill (it is in every chat) or may unlock it when the task needs it. Playbooks are markdown in <code>vault/skills</code>: EDITH writes new ones when she learns a procedure. Lessons from mistakes are on <Link className="text-brand underline-offset-2 hover:underline" href="/settings/learning">Learning</Link>.</p>
        </div>
        {packs.error && <LoadError message={packs.error} onRetry={packs.reload} title="Skills unavailable" />}
        {!packs.data && !packs.error && <Skeleton className="h-48" />}
        {packs.data?.length === 0 && <EmptyState description="Skills appear here when a plugin, the vault or an MCP server adds one." title="No skills" />}
        {groups.map((g) => (
          <div className="flex flex-col gap-2" key={g.source}>
            <h3 className="font-medium text-sm">{SOURCE[g.source]} <span className="text-muted-foreground tabular-nums">· {g.rows.length}</span></h3>
            <ul className="flex flex-col divide-y rounded-xl border bg-card">
              {g.rows.map(({ pack, starts, allows }) => (
                <li className={cn("flex flex-col gap-1.5 px-4 py-3 sm:flex-row sm:items-start sm:gap-4", !pack.available && "opacity-60")} key={pack.name}>
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="flex flex-wrap items-center gap-2">
                      <code className="font-medium text-sm">{pack.name}</code>
                      {pack.tools.length > 0 && <span className="text-muted-foreground text-xs">{pack.tools.length} tool{pack.tools.length === 1 ? "" : "s"}</span>}
                      {pack.scripts.length > 0 && <span className="rounded bg-warning/15 px-1.5 py-0.5 text-[0.65rem] text-warning-foreground">Scripts need approval</span>}
                      {!pack.available && <span className="text-muted-foreground text-xs">Unavailable</span>}
                    </span>
                    <span className="text-muted-foreground text-xs leading-relaxed">{pack.summary}</span>
                  </div>
                  <div className="flex shrink-0 flex-wrap gap-1 sm:max-w-[45%] sm:justify-end">
                    {starts.map((m) => <span className="rounded-md bg-brand-soft px-1.5 py-0.5 text-[0.7rem] text-brand" key={m.id} title="Starts with it">{m.emoji} {m.name}</span>)}
                    {allows.map((m) => <span className="rounded-md bg-muted px-1.5 py-0.5 text-[0.7rem] text-muted-foreground" key={m.id} title="May unlock it">{m.emoji} {m.name}</span>)}
                    {starts.length + allows.length === 0 && <span className="text-muted-foreground text-xs">No mode uses it</span>}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>

      {editing !== null && drafts.length > 0 && (
        <ModesDialog
          activeId={editing}
          key={editing}
          modes={drafts}
          onChanged={() => Promise.all([modes.reload(), packs.reload()])}
          onOpenChange={(open) => !open && setEditing(null)}
          onUse={() => undefined}
          open
        />
      )}
    </div>
  );
}
