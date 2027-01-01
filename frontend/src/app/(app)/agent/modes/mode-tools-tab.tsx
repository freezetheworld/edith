"use client";

// The Tools tab: packs are the primary switch (Off / On demand / From start); individual tools can be trimmed inside a pack.
// Pack, plugin and tool names come from the running app; risk comes from the tools API.

import { ChevronDownIcon, SearchIcon, TriangleAlertIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { SegmentedControl } from "@/components/kit";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/use-api";
import type { AgentPack, PluginRow } from "@/lib/agent";
import { cn } from "@/lib/utils";
import { type AgentModeDraft, enabledPackCount, modeTools, packState, RISK_META, type ModePackState, type Risk } from "./modes";

const SOURCE_LABEL: Record<AgentPack["source"], string> = { builtin: "Built-in", vault: "Vault", skill: "Playbook", mcp: "MCP" };
type ToolRow = { name: string; description: string; risk?: string; plugin?: string };

export function ModeToolsTab({ mode, update, readOnly }: { mode: AgentModeDraft; update: (patch: Partial<AgentModeDraft>) => void; readOnly: boolean }) {
  const packs = useApi<AgentPack[]>("/agent/packs");
  const plugins = useApi<PluginRow[]>("/agent/plugins");
  const tools = useApi<ToolRow[]>("/agent/tools");
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set([...mode.packsStart, ...mode.packsAllowed]));
  const q = query.trim().toLowerCase();

  const packTools = useMemo(() => Object.fromEntries((packs.data ?? []).map((p) => [p.name, p.tools])) as Record<string, string[]>, [packs.data]);
  const toolByName = useMemo(() => new Map((tools.data ?? []).map((t) => [t.name, t])), [tools.data]);
  const pluginByName = useMemo(() => new Map((plugins.data ?? []).map((p) => [p.name, p])), [plugins.data]);
  const pluginTitle = (name?: string) => (name ? pluginByName.get(name)?.title ?? name : "—");
  const packToolSet = useMemo(() => new Set(Object.values(packTools).flat()), [packTools]);
  const core = useMemo(() => (tools.data ?? []).filter((t) => !packToolSet.has(t.name)).sort((a, b) => a.name.localeCompare(b.name)), [tools.data, packToolSet]);
  const counts = enabledPackCount(mode);
  const total = modeTools(mode, packTools).length;
  const order = { start: 0, demand: 1, off: 2 } as const;
  const packRows = [...(packs.data ?? [])].sort((a, b) => order[packState(mode, a.name)] - order[packState(mode, b.name)] || a.name.localeCompare(b.name));

  const setPack = (pack: AgentPack, next: ModePackState) => {
    const names = pack.tools;
    const packsStart = next === "start" ? [...new Set([...mode.packsStart, pack.name])] : mode.packsStart.filter((n) => n !== pack.name);
    const packsAllowed = next === "demand" ? [...new Set([...mode.packsAllowed, pack.name])] : mode.packsAllowed.filter((n) => n !== pack.name);
    update({ packsStart, packsAllowed, disabledTools: next === "off" ? mode.disabledTools : mode.disabledTools.filter((t) => !names.includes(t)) });
    if (next !== "off") setExpanded((e) => new Set(e).add(pack.name));
  };

  const togglePackTool = (tool: string) =>
    update({ disabledTools: mode.disabledTools.includes(tool) ? mode.disabledTools.filter((t) => t !== tool) : [...mode.disabledTools, tool] });

  const toggleCore = (tool: string) =>
    update({ coreTools: mode.coreTools.includes(tool) ? mode.coreTools.filter((t) => t !== tool) : [...mode.coreTools, tool] });

  if (!packs.data || !plugins.data || !tools.data) {
    return (
      <div className="flex flex-col gap-2 p-5">
        <Skeleton className="h-5 w-48" />
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
    );
  }

  return (
    <fieldset className="flex flex-col gap-4 border-0 p-5" disabled={readOnly}>
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex h-8 min-w-48 flex-1 items-center gap-2 rounded-lg border bg-background px-2.5">
          <SearchIcon className="size-3.5 shrink-0 text-muted-foreground" />
          <input aria-label="Search packs and tools" className="min-w-0 flex-1 bg-transparent text-xs outline-none placeholder:text-muted-foreground" onChange={(e) => setQuery(e.target.value)} placeholder="Search packs or tools…" value={query} />
        </div>
        <span className="text-muted-foreground text-xs tabular-nums">
          {total} tools · {counts.start} from start · {counts.demand} on demand
        </span>
      </div>

      <p className="rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-[0.7rem] text-muted-foreground">
        Packs are the capability unit. <b className="text-foreground">From start</b> shows their notes and tools immediately; <b className="text-foreground">On demand</b> lets the model unlock them with <code>use(pack)</code>.
      </p>

      <div className="flex flex-col gap-2">
        {packRows
          .filter((p) => !q || p.name.toLowerCase().includes(q) || p.summary.toLowerCase().includes(q) || p.tools.some((t) => t.toLowerCase().includes(q)))
          .map((pack) => {
            const state = packState(mode, pack.name);
            const open = expanded.has(pack.name) || !!q;
            const owners = [...new Set(pack.tools.map((t) => toolByName.get(t)?.plugin).filter(Boolean))].map((name) => pluginTitle(name));
            const offline = pack.tools.length > 0 && pack.tools.every((t) => pluginByName.get(toolByName.get(t)?.plugin ?? "")?.state === "disposed");
            const shownTools = pack.tools.filter((t) => !q || t.toLowerCase().includes(q));
            return (
              <div className={cn("overflow-hidden rounded-xl border", state !== "off" && "border-brand/30")} key={pack.name}>
                <div className="flex flex-wrap items-start gap-2.5 p-3">
                  <button aria-expanded={open} aria-label={open ? `Collapse ${pack.name}` : `Expand ${pack.name}`} className="mt-0.5 text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setExpanded((e) => { const next = new Set(e); if (next.has(pack.name)) next.delete(pack.name); else next.add(pack.name); return next; })} type="button">
                    <ChevronDownIcon className={cn("size-4 motion-control", !open && "-rotate-90")} />
                  </button>
                  <div className="min-w-0 flex-1">
                    <p className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-sm">{pack.name}</span>
                      <span className="rounded bg-muted px-1.5 py-0.5 text-[0.62rem] text-muted-foreground">{SOURCE_LABEL[pack.source]}</span>
                      <span className="text-[0.62rem] text-muted-foreground">{pack.tools.length} tools</span>
                      {owners.map((owner) => <span className="rounded bg-brand-soft px-1.5 py-0.5 text-[0.62rem] text-brand" key={owner}>{owner}</span>)}
                      {offline && <span className="flex items-center gap-1 rounded bg-destructive/10 px-1.5 py-0.5 text-[0.62rem] text-destructive-foreground"><TriangleAlertIcon className="size-2.5" /> Globally off</span>}
                      {!pack.available && <span className="rounded bg-warning/15 px-1.5 py-0.5 text-[0.62rem] text-warning-foreground">Needs env</span>}
                    </p>
                    <p className="mt-0.5 text-muted-foreground text-xs">{pack.summary}</p>
                  </div>
                  <SegmentedControl
                    aria-label={`${pack.name} availability`}
                    className="shrink-0"
                    onValueChange={(next) => setPack(pack, next)}
                    options={[{ value: "off", label: "Off" }, { value: "demand", label: "On demand" }, { value: "start", label: "From start" }]}
                    size="sm"
                    value={state}
                  />
                </div>
                {open && (
                  <div className="flex flex-col gap-0.5 border-t bg-muted/15 px-3 py-2">
                    {shownTools.length === 0 && <p className="px-1 py-1 text-muted-foreground text-xs">No tool matches “{query}”.</p>}
                    {shownTools.map((tool) => {
                      const record = toolByName.get(tool);
                      const plugin = pluginByName.get(record?.plugin ?? "");
                      const disabled = state === "off" || plugin?.state === "disposed";
                      const risk = RISK_META[((record?.risk ?? "read") as Risk)] ?? RISK_META.read;
                      const checked = state !== "off" && !mode.disabledTools.includes(tool);
                      return (
                        <label className={cn("flex items-center gap-2 rounded-md px-1 py-1 text-xs", disabled ? "opacity-50" : "hover:bg-accent/40")} key={tool}>
                          <input checked={checked} className="size-3.5 accent-[var(--brand)]" disabled={disabled} onChange={() => togglePackTool(tool)} type="checkbox" />
                          <code className="min-w-0 truncate">{tool}</code>
                          <span className={cn("ms-auto flex shrink-0 items-center gap-1", risk.text)} title={`${risk.label} risk`}>
                            <span className={cn("size-1.5 rounded-full", risk.dot)} /> {risk.label}
                          </span>
                          <span className="w-20 shrink-0 truncate text-end text-muted-foreground text-[0.62rem]" title={pluginTitle(record?.plugin)}>{plugin?.state === "disposed" ? "Globally off" : pluginTitle(record?.plugin)}</span>
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
      </div>

      <section className="flex flex-col gap-1.5 border-t pt-4">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h4 className="font-medium text-sm">Core tools</h4>
            <p className="text-muted-foreground text-xs">Not part of a pack: asking you, the plan, goals, memory and the vault.</p>
          </div>
          <span className="text-muted-foreground text-xs tabular-nums">{mode.coreTools.length} on</span>
        </div>
        <div className="grid gap-0.5 md:grid-cols-2">
          {core.filter((t) => !q || t.name.toLowerCase().includes(q) || t.description.toLowerCase().includes(q)).map((tool) => {
            const plugin = pluginByName.get(tool.plugin ?? "");
            const disabled = plugin?.state === "disposed";
            const risk = RISK_META[((tool.risk ?? "read") as Risk)] ?? RISK_META.read;
            return (
              <label className={cn("flex items-center gap-2 rounded-md px-1 py-1 text-xs", disabled ? "opacity-50" : "hover:bg-accent/40")} key={tool.name} title={tool.description}>
                <input checked={mode.coreTools.includes(tool.name)} className="size-3.5 accent-[var(--brand)]" disabled={disabled} onChange={() => toggleCore(tool.name)} type="checkbox" />
                <code className="min-w-0 truncate">{tool.name}</code>
                <span className={cn("ms-auto flex shrink-0 items-center gap-1", risk.text)}><span className={cn("size-1.5 rounded-full", risk.dot)} /> {risk.label}</span>
                <span className="w-20 shrink-0 truncate text-end text-muted-foreground text-[0.62rem]">{pluginTitle(tool.plugin)}</span>
              </label>
            );
          })}
          {core.length === 0 && <p className="px-1 py-2 text-muted-foreground text-xs">No core tools available.</p>}
        </div>
      </section>
    </fieldset>
  );
}
