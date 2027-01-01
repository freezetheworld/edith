"use client";

// Prompt, model/limits and history tabs for one mode. History is real: the modes API versions every save.

import { HistoryIcon, LockIcon, RotateCcwIcon } from "lucide-react";
import Link from "next/link";
import { SegmentedControl } from "@/components/kit";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import type { AgentMode, Autonomy, CrewSize, Reasoning } from "@/lib/agent";import { api } from "@/lib/api";
import { type AgentModeDraft, composePrompt, fromApi } from "./modes";

const AUTONOMY_ORDER: Record<Autonomy, number> = { read_only: 0, ask: 1, yolo: 2 };
const CREW_ORDER: Record<CrewSize, number> = { 2: 0, 4: 1, 6: 2, 8: 3 };

export function ModePromptTab({ mode, update, readOnly }: { mode: AgentModeDraft; update: (patch: Partial<AgentModeDraft>) => void; readOnly: boolean }) {
  const add = (line: string) => update({ instructions: `${mode.instructions.trim()}${mode.instructions.trim() ? "\n\n" : ""}${line}` });
  const charter = useApi<{ text: string }>(mode.isBuiltin ? "/vault/charter" : null);
  return (
    <fieldset className="flex flex-col gap-4 border-0 p-5" disabled={readOnly}>
      <div>
        <h3 className="font-medium text-sm">Mode instructions</h3>
        <p className="text-muted-foreground text-xs">Appended to EDITH’s base persona. The persona, the safety rules and the untrusted-content rules cannot be removed here.</p>
      </div>
      <Textarea
        aria-label={`${mode.name} instructions`}
        className="min-h-52 font-mono text-xs leading-relaxed"
        onChange={(e) => update({ instructions: e.target.value })}
        placeholder="What this mode cares about, how it works, what it must never do…"
        value={mode.instructions}
      />
      <div className="flex flex-wrap gap-1.5">
        {[
          "Inspect before you change anything.",
          "Cite the sources you used as [n].",
          "Ask before an action that affects other people.",
          "Keep the smallest correct change and prove it.",
        ].map((line) => (
          <button className="rounded-full border px-2.5 py-1 text-[0.7rem] text-muted-foreground outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" key={line} onClick={() => add(line)} type="button">
            + {line}
          </button>
        ))}
      </div>

      <details className="rounded-xl border bg-muted/20">
        <summary className="flex cursor-pointer items-center gap-2 px-3 py-2 font-medium text-xs">
          <LockIcon className="size-3.5 text-muted-foreground" /> Base persona and safety (read-only)
        </summary>
        <div className="border-t px-3 py-2 text-muted-foreground text-xs leading-relaxed">
          EDITH’s long-lived personal-agent prompt, the untrusted-content envelope, the injection rules and the approval language. A mode can add
          instructions after them; it cannot weaken or delete them. The owner’s charter and memory are edited in{" "}
          <Link className="underline hover:text-foreground" href="/settings/memory">Settings → Memory &amp; charter</Link>.
        </div>
        {mode.isBuiltin && (
          <div className="border-t px-3 py-2">
            <p className="font-medium text-xs">Owner charter (same file as Settings)</p>
            <pre className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap font-mono text-[0.65rem] text-muted-foreground">{charter.data?.text || "Loading…"}</pre>
          </div>
        )}
      </details>

      <div>
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <h3 className="font-medium text-sm">Preview of the system prompt</h3>
          <span className="text-muted-foreground text-[0.65rem] tabular-nums">{composePrompt(mode).length} chars</span>
        </div>
        <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-xl border bg-muted/20 p-3 font-mono text-[0.68rem] leading-relaxed">{composePrompt(mode)}</pre>
      </div>
    </fieldset>
  );
}

export function ModeLimitsTab({ mode, update, readOnly }: { mode: AgentModeDraft; update: (patch: Partial<AgentModeDraft>) => void; readOnly: boolean }) {
  const setDefault = (value: Autonomy) => update({ autonomyDefault: value, ...(AUTONOMY_ORDER[value] > AUTONOMY_ORDER[mode.autonomyCeiling] ? { autonomyCeiling: value } : {}) });
  const setCeiling = (value: Autonomy) => update({ autonomyCeiling: value, ...(AUTONOMY_ORDER[mode.autonomyDefault] > AUTONOMY_ORDER[value] ? { autonomyDefault: value } : {}) });
  const setCrewDefault = (value: CrewSize) => update({ crewDefault: value, ...(CREW_ORDER[value] > CREW_ORDER[mode.crewMax] ? { crewMax: value } : {}) });
  const setCrewMax = (value: CrewSize) => update({ crewMax: value, ...(CREW_ORDER[mode.crewDefault] > CREW_ORDER[value] ? { crewDefault: value } : {}) });

  return (
    <fieldset className="flex flex-col gap-6 border-0 p-5" disabled={readOnly}>
      <section className="flex flex-col gap-3">
        <div>
          <h3 className="font-medium text-sm">Model and routing</h3>
          <p className="text-muted-foreground text-xs">Defaults for new chats in this mode. The composer can still choose another provider or model; the mode never overrides an explicit choice.</p>
        </div>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium text-xs">Preferred model</span>
          <Input onChange={(e) => update({ model: e.target.value })} placeholder="Auto (the router decides)" value={mode.model} />
        </label>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-medium text-xs">Provider tier</span>
          <SegmentedControl
            aria-label="Provider tier"
            onValueChange={(value) => update({ tier: value as AgentModeDraft["tier"] })}
            options={[{ value: "paid", label: "Paid first" }, { value: "free", label: "Free first" }, { value: "any", label: "Any" }]}
            size="sm"
            value={mode.tier}
          />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-medium text-xs">Reasoning default</span>
          <SegmentedControl
            aria-label="Reasoning default"
            onValueChange={(value) => update({ reasoningDefault: value as Reasoning })}
            options={[{ value: "", label: "Auto" }, { value: "low", label: "Low" }, { value: "medium", label: "Medium" }, { value: "high", label: "High" }]}
            size="sm"
            value={mode.reasoningDefault}
          />
          <span className="text-muted-foreground text-[0.65rem]">On/Off models get their own two-way control from the model catalogue.</span>
        </div>
      </section>

      <section className="flex flex-col gap-3 border-t pt-5">
        <div>
          <h3 className="flex items-center gap-1.5 font-medium text-sm">Permissions</h3>
          <p className="text-muted-foreground text-xs">The chat’s own choice is clamped to the ceiling. A mode cannot be bypassed from the composer, `/autonomy` or a stale turn.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="w-20 font-medium text-xs">Default</span>
          <SegmentedControl aria-label="Default permission" onValueChange={setDefault} options={[{ value: "read_only", label: "Read only" }, { value: "ask", label: "Ask first" }, { value: "yolo", label: "YOLO" }]} size="sm" value={mode.autonomyDefault} />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="w-20 font-medium text-xs">Ceiling</span>
          <SegmentedControl aria-label="Permission ceiling" onValueChange={setCeiling} options={[{ value: "read_only", label: "Read only" }, { value: "ask", label: "Ask first" }, { value: "yolo", label: "YOLO" }]} size="sm" value={mode.autonomyCeiling} />
        </div>
        {mode.autonomyCeiling !== "yolo" && (
          <p className="flex items-start gap-1.5 rounded-lg border border-warning/30 bg-warning/5 px-2.5 py-2 text-[0.7rem] text-muted-foreground">
            <LockIcon className="mt-px size-3.5 shrink-0" /> This mode can never run YOLO, even if the chat asks for it.
          </p>
        )}
      </section>

      <section className="flex flex-col gap-3 border-t pt-5">
        <div>
          <h3 className="font-medium text-sm">Crew and step budget</h3>
          <p className="text-muted-foreground text-xs">How many specialist agents one delegate call may start, and how many model/tool rounds a turn may take.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="w-20 font-medium text-xs">Crew default</span>
          <SegmentedControl aria-label="Crew default" onValueChange={(value) => setCrewDefault(Number(value) as CrewSize)} options={[{ value: "2", label: "2" }, { value: "4", label: "4" }, { value: "6", label: "6" }, { value: "8", label: "8" }]} size="sm" value={String(mode.crewDefault)} />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="w-20 font-medium text-xs">Crew max</span>
          <SegmentedControl aria-label="Crew max" onValueChange={(value) => setCrewMax(Number(value) as CrewSize)} options={[{ value: "2", label: "2" }, { value: "4", label: "4" }, { value: "6", label: "6" }, { value: "8", label: "8" }]} size="sm" value={String(mode.crewMax)} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium text-xs">Max steps per turn</span>
            <Input inputMode="numeric" min={1} max={500} onChange={(e) => update({ maxSteps: Math.max(1, Math.min(500, Number(e.target.value) || 1)) })} type="number" value={mode.maxSteps} />
            <span className="text-muted-foreground text-[0.65rem]">0 means the global default; the editor keeps 1–500.</span>
          </label>
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium text-xs">Temperature (optional)</span>
            <Input inputMode="decimal" onChange={(e) => update({ temperature: e.target.value })} placeholder="Provider default (0.2)" value={mode.temperature} />
            <span className="text-muted-foreground text-[0.65rem]">Advanced; the API will pass it per mode.</span>
          </label>
        </div>
      </section>
    </fieldset>
  );
}

type Version = { version: number; config: Record<string, unknown>; at: string; current: boolean };

export function ModeHistoryTab({ mode, readOnly, onChanged, onRestored }: { mode: AgentModeDraft; readOnly: boolean; onChanged: () => Promise<unknown>; onRestored: (mode: AgentModeDraft) => void }) {
  const versions = useApi<Version[]>(mode.id > 0 ? `/agent/modes/${mode.id}/versions` : null);
  const restore = async (version: number) => {
    try {
      const saved = await api<AgentMode>(`/agent/modes/${mode.id}/restore/${version}`, { method: "POST" });
      onRestored(fromApi(saved));
      await onChanged();
      versions.reload();
      notify(`Restored version ${version}`);
    } catch (error) {
      fail(error, "Could not restore that version");
    }
  };
  return (
    <div className="flex flex-col gap-4 p-5">
      <div>
        <h3 className="flex items-center gap-1.5 font-medium text-sm"><HistoryIcon className="size-4" /> Versions</h3>
        <p className="text-muted-foreground text-xs">Every save creates a version; chats use the active one. Restoring writes a new version, never history.</p>
      </div>
      {readOnly ? (
        <p className="rounded-lg border bg-muted/30 px-3 py-2 text-[0.7rem] text-muted-foreground">Built-in modes do not have versions. Duplicate this one to customise it.</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {(versions.data ?? [{ version: mode.version || 1, at: mode.updatedAt, current: true } as Version]).map((entry) => (
            <li className="flex items-center gap-3 rounded-xl border bg-card px-3 py-2.5" key={`${entry.version}-${entry.at}`}>
              <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted font-mono text-xs">v{entry.version}</span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5 font-medium text-sm">
                  {entry.current ? "Current" : `Version ${entry.version}`}
                  {entry.current && <span className="rounded-full bg-brand-soft px-1.5 py-px text-[0.6rem] text-brand">active</span>}
                </span>
                <span className="text-muted-foreground text-xs">{entry.at ? new Date(entry.at).toLocaleString() : "Not saved yet"}</span>
              </span>
              <Button disabled={entry.current || readOnly || mode.id === 0} onClick={() => void restore(entry.version)} size="sm" variant="outline">
                <RotateCcwIcon /> Restore
              </Button>
            </li>
          ))}
          {versions.data?.length === 0 && <li className="px-2 py-2 text-muted-foreground text-xs">No earlier versions yet.</li>}
        </ol>
      )}
      <p className="rounded-lg border bg-muted/30 px-3 py-2 text-[0.7rem] text-muted-foreground">
        Saving a mode keeps the previous configuration here. The chat keeps using the active version.
      </p>
    </div>
  );
}
