"use client";

// EDITH is built from plugins: each one owns what it brings (tools, panels, commands, what it adds to the prompt), and switching
// it off takes all of that away. This page is where you see and control them.

import { ChevronDownIcon, LockIcon, TriangleAlertIcon } from "lucide-react";
import { useState } from "react";
import { ConfirmDialog, EmptyState } from "@/components/kit";
import { LoadError } from "@/components/studio-ui";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { toastManager } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import type { AgentPack, PluginRow } from "@/lib/agent";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

const GROUP_HINT: Record<string, string> = {
  Core: "EDITH can't run without these, so they stay on.",
  "Safety and limits": "Keep the agent within bounds and check its work.",
  "Memory and tokens": "Keep long chats affordable without losing anything.",
  Conversation: "How the agent works with you.",
  Tools: "What the agent can reach. Switching one off removes its tools from every chat.",
};

const SOURCE: Record<AgentPack["source"], { label: string; hint: string }> = {
  builtin: { label: "Built in", hint: "Ships with Sanctuary" },
  vault: { label: "Vault", hint: "Written by you or by the agent (vault/packs)" },
  skill: { label: "Playbook", hint: "A playbook in vault/skills or a SKILL.md, run with /pack" },
  mcp: { label: "MCP", hint: "From an MCP server in ~/.config/sanctuary/mcp.json" },
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

function Chip({ children, tone }: { children: React.ReactNode; tone?: "panel" | "command" }) {
  return <span className={cn("rounded-md px-1.5 py-0.5 text-[0.7rem]", tone === "panel" ? "bg-brand-soft text-brand" : tone === "command" ? "bg-info/15 text-info-foreground" : "bg-muted text-muted-foreground")}>{children}</span>;
}

function PluginCard({ plugin, busy, onSwitch }: { plugin: PluginRow; busy: boolean; onSwitch: (on: boolean) => void }) {
  const [open, setOpen] = useState(false);
  const on = plugin.state === "active";
  const tools = plugin.owns.tools ?? [];
  const panels = plugin.owns.panels ?? [];
  const commands = plugin.owns.commands ?? [];
  return (
    <li className={cn("flex flex-col gap-2 rounded-xl border bg-card p-3 motion-control", !on && "opacity-70", plugin.state === "failed" && "border-destructive/50 opacity-100")}>
      <div className="flex items-start gap-3">
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-sm">{plugin.title}</span>
            {plugin.state === "failed" && <span className="text-destructive-foreground text-xs">Failed to start</span>}
            {plugin.state === "pending" && <span className="text-warning-foreground text-xs">Waiting for {plugin.waiting_for.join(", ") || "something"}</span>}
            {plugin.state === "disposed" && <span className="text-muted-foreground text-xs">Off</span>}
          </span>
          <span className="text-muted-foreground text-xs leading-relaxed">{plugin.summary}</span>
          {plugin.error && <span className="text-destructive-foreground text-xs [overflow-wrap:anywhere]">{plugin.error}</span>}
        </div>
        {plugin.required ? (
          <span aria-label="Always on" className="mt-0.5 text-muted-foreground" title="EDITH can't run without this"><LockIcon className="size-4" /></span>
        ) : (
          <Switch aria-label={`${plugin.title}: ${on ? "on" : "off"}`} checked={on} disabled={busy} onCheckedChange={onSwitch} />
        )}
      </div>
      {tools.length + panels.length + commands.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          {panels.map((p) => <Chip key={p} tone="panel">{p.charAt(0).toUpperCase() + p.slice(1)} panel</Chip>)}
          {commands.map((c) => <Chip key={c} tone="command">/{c}</Chip>)}
          {tools.length > 0 && (
            <button aria-expanded={open} className="inline-flex items-center gap-0.5 rounded-md bg-muted px-1.5 py-0.5 text-[0.7rem] text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setOpen(!open)} type="button">
              {plural(tools.length, "tool")}
              <ChevronDownIcon className={cn("size-3 motion-control", open && "rotate-180")} />
            </button>
          )}
        </div>
      )}
      {open && (
        <div className="flex flex-wrap gap-1">
          {tools.map((tool) => <code className="rounded bg-muted px-1.5 py-0.5 text-[0.7rem]" key={tool}>{tool}</code>)}
        </div>
      )}
    </li>
  );
}

function AddedPack({ pack }: { pack: AgentPack }) {
  return (
    <li className={cn("flex flex-col gap-1 rounded-xl border bg-card p-3", !pack.available && "opacity-60")}>
      <span className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-sm">{pack.name}</span>
        <span className="rounded bg-muted px-1.5 py-0.5 text-[0.65rem] text-muted-foreground" title={SOURCE[pack.source].hint}>{SOURCE[pack.source].label}</span>
        {pack.scripts.length > 0 && <span className="rounded bg-warning/15 px-1.5 py-0.5 text-[0.65rem] text-warning-foreground">Scripts need your approval</span>}
        {!pack.available && <span className="text-muted-foreground text-xs">Unavailable</span>}
      </span>
      <span className="text-muted-foreground text-xs">{pack.summary}</span>
    </li>
  );
}

export function PluginsView() {
  const plugins = useApi<PluginRow[]>("/agent/plugins");
  const packs = useApi<AgentPack[]>("/agent/packs");
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<PluginRow | null>(null);

  const change = async (plugin: PluginRow, on: boolean) => {
    setBusy(plugin.name);
    try {
      await api(`/agent/plugins/${plugin.name}/${on ? "reload" : "unload"}`, { method: "POST" });
      await plugins.reload();
    } catch (error) {
      toastManager.add({ title: `Could not switch ${plugin.title} ${on ? "on" : "off"}`, description: error instanceof Error ? error.message : String(error), type: "error" });
    } finally {
      setBusy(null);
    }
  };

  const rows = plugins.data ?? [];
  const groups = [...new Set(rows.map((p) => p.group))];
  const added = (packs.data ?? []).filter((p) => p.source !== "builtin");
  const onCount = rows.filter((p) => p.state === "active").length;

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">Plugins</h2>
          <p className="max-w-2xl text-muted-foreground text-sm">EDITH is built from plugins. Each one brings its own tools, panels and commands, and switching it off takes all of them away, for new steps in every chat. It stays off until you switch it back on.</p>
        </div>
        {rows.length > 0 && <span className="text-muted-foreground text-sm tabular-nums">{onCount} of {rows.length} on</span>}
      </div>

      {plugins.error && <LoadError message={plugins.error} onRetry={plugins.reload} title="Plugins unavailable" />}
      {!plugins.data && !plugins.error && <Skeleton className="h-64" />}

      {groups.map((group) => (
        <section className="flex flex-col gap-2" key={group}>
          <div>
            <h3 className="font-medium text-sm">{group}</h3>
            <p className="text-muted-foreground text-xs">{GROUP_HINT[group]}</p>
          </div>
          <ul className="grid items-start gap-2 lg:grid-cols-2 2xl:grid-cols-3">
            {rows.filter((p) => p.group === group).map((plugin) => (
              <PluginCard
                busy={busy === plugin.name}
                key={plugin.name}
                onSwitch={(on) => {
                  if (!on && plugin.caution) setConfirm(plugin);
                  else void change(plugin, on);
                }}
                plugin={plugin}
              />
            ))}
          </ul>
        </section>
      ))}

      {plugins.data && (
        <section className="flex flex-col gap-2">
          <div>
            <h3 className="font-medium text-sm">Added packs</h3>
            <p className="max-w-2xl text-muted-foreground text-xs">Extras written by you or the agent, or connected over MCP. The agent unlocks them when it needs them. Any scripts in them need your approval to run.</p>
          </div>
          {added.length === 0 ? <EmptyState description="When you or the agent add a pack, it appears here." title="None yet" /> : <ul className="grid items-start gap-2 lg:grid-cols-2 2xl:grid-cols-3">{added.map((p) => <AddedPack key={p.name} pack={p} />)}</ul>}
        </section>
      )}

      <ConfirmDialog
        confirmLabel="Switch off"
        description={confirm?.caution ?? ""}
        destructive
        onConfirm={async () => {
          if (confirm) await change(confirm, false);
        }}
        onOpenChange={(open) => !open && setConfirm(null)}
        open={!!confirm}
        title={confirm ? `Switch off ${confirm.title}?` : ""}
      >
        <p className="flex items-center gap-2 text-muted-foreground text-xs"><TriangleAlertIcon className="size-3.5" /> It stays off after a restart, until you switch it back on.</p>
      </ConfirmDialog>
    </div>
  );
}
