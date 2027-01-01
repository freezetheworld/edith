"use client";

// The Agent modes manager, wired to /agent/modes. EDITH is the locked default; custom modes are created here.

import { BrainIcon, CopyIcon, FileTextIcon, HistoryIcon, LockIcon, PlusIcon, SearchIcon, SlidersHorizontalIcon, StarIcon, Trash2Icon, WrenchIcon, XIcon } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { ConfirmDialog } from "@/components/kit";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogPopup } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { AgentMode } from "@/lib/agent";
import { cn } from "@/lib/utils";
import { ModeHistoryTab, ModeLimitsTab, ModePromptTab } from "./mode-tabs";
import { ModeToolsTab } from "./mode-tools-tab";
import { type AgentModeDraft, blankMode, fromApi, type ModeTab, slugify, toPayload } from "./modes";

const TABS: { id: ModeTab; label: string; icon: typeof FileTextIcon }[] = [
  { id: "details", label: "Details", icon: SlidersHorizontalIcon },
  { id: "prompt", label: "Prompt", icon: FileTextIcon },
  { id: "tools", label: "Tools", icon: WrenchIcon },
  { id: "limits", label: "Model & limits", icon: BrainIcon },
  { id: "history", label: "History", icon: HistoryIcon },
];

export function ModesDialog({
  open,
  onOpenChange,
  modes,
  activeId,
  onUse,
  onChanged,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  modes: AgentModeDraft[];
  activeId: number;
  onUse: (id: number) => void;
  onChanged: () => Promise<unknown>;
}) {
  const initial = modes.find((m) => m.id === activeId) ?? modes.find((m) => m.isDefault) ?? modes[0] ?? blankMode();
  const [draft, setDraft] = useState<AgentModeDraft>(initial);
  const [tab, setTab] = useState<ModeTab>("details");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<"save" | "duplicate" | "delete" | "default" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [pendingMode, setPendingMode] = useState<AgentModeDraft | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? modes.filter((m) => `${m.name} ${m.slug} ${m.description}`.toLowerCase().includes(q)) : modes;
  }, [modes, query]);
  const server = modes.find((m) => m.id === draft.id);
  const dirty = draft.id === 0 ? true : server ? JSON.stringify(draft) !== JSON.stringify(server) : true;
  const readOnly = draft.isBuiltin;
  const canDelete = !readOnly && !draft.isDefault && draft.id !== 0;
  const update = (patch: Partial<AgentModeDraft>) => setDraft((d: AgentModeDraft) => ({ ...d, ...patch }));

  const choose = (mode: AgentModeDraft) => {
    if (dirty && !readOnly && draft.id !== mode.id) {
      setPendingMode(mode);
      return;
    }
    setDraft(mode);
    setTab("details");
  };

  const save = async (): Promise<AgentModeDraft | null> => {
    if (readOnly) return draft;
    setBusy("save");
    try {
      const body = toPayload({ ...draft, slug: draft.slug || slugify(draft.name) });
      const saved = draft.id === 0 ? await api<AgentMode>("/agent/modes", { method: "POST", body }) : await api<AgentMode>(`/agent/modes/${draft.id}`, { method: "PATCH", body });
      const next = fromApi(saved);
      setDraft(next);
      await onChanged();
      notify(draft.id === 0 ? "Mode created" : "Mode saved");
      return next;
    } catch (error) {
      fail(error, "Could not save the mode");
      return null;
    } finally {
      setBusy(null);
    }
  };

  const use = async () => {
    const saved = readOnly ? draft : dirty ? await save() : draft;
    if (!saved) return;
    onUse(saved.id);
    onOpenChange(false);
  };

  const duplicate = async () => {
    if (draft.id === 0) return save();
    setBusy("duplicate");
    try {
      const saved = await api<AgentMode>(`/agent/modes/${draft.id}/duplicate`, { method: "POST" });
      const next = fromApi(saved);
      setDraft(next);
      await onChanged();
      notify(`Duplicated as ${next.name}`);
    } catch (error) {
      fail(error, "Could not duplicate the mode");
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy("delete");
    try {
      await api(`/agent/modes/${draft.id}`, { method: "DELETE" });
      await onChanged();
      const remaining = modes.filter((m) => m.id !== draft.id);
      const next = remaining.find((m) => m.isDefault) ?? remaining[0];
      setDraft(next ?? blankMode());
      setConfirmDelete(false);
      notify("Mode deleted");
    } catch (error) {
      fail(error, "Could not delete the mode");
    } finally {
      setBusy(null);
    }
  };

  const makeDefault = async () => {
    if (draft.isDefault || draft.id === 0) return;
    setBusy("default");
    try {
      const saved = await api<AgentMode>(`/agent/modes/${draft.id}/default`, { method: "POST" });
      setDraft(fromApi(saved));
      await onChanged();
      notify(`${draft.name} is now the default mode`);
    } catch (error) {
      fail(error, "Could not set the default mode");
    } finally {
      setBusy(null);
    }
  };

  const create = () => {
    setDraft(blankMode());
    setTab("details");
  };

  return (
    <Dialog onOpenChange={onOpenChange} open={open}>
      <DialogPopup className="h-[min(92dvh,46rem)] w-[min(96vw,66rem)] max-w-none overflow-hidden p-0" showCloseButton={false}>
        <div className="flex h-full min-h-0 flex-col">
          <div className="flex min-h-0 flex-1">
            <aside className="flex w-56 shrink-0 flex-col border-e bg-card/40 md:w-60">
              <div className="flex items-center justify-between gap-2 px-3 pt-3 pb-2">
                <h2 className="font-heading font-semibold text-sm">Agent modes</h2>
                <Button aria-label="New mode" onClick={create} size="icon-sm" title="New mode" variant="ghost">
                  <PlusIcon />
                </Button>
              </div>
              <div className="mx-2 mb-2 flex h-8 items-center gap-2 rounded-lg border bg-background px-2.5">
                <SearchIcon className="size-3.5 shrink-0 text-muted-foreground" />
                <input aria-label="Search modes" className="min-w-0 flex-1 bg-transparent text-xs outline-none placeholder:text-muted-foreground" onChange={(e) => setQuery(e.target.value)} placeholder="Search modes…" value={query} />
              </div>
              <ul className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-1.5 pb-2">
                {draft.id === 0 && (
                  <li>
                    <div className="flex items-center gap-2 rounded-lg bg-accent px-2 py-1.5">
                      <span aria-hidden="true" className="text-base leading-none">{draft.emoji}</span>
                      <span className="flex min-w-0 flex-1 flex-col">
                        <span className="truncate font-medium text-sm">{draft.name || "New mode"}</span>
                        <span className="text-[0.65rem] text-muted-foreground">not saved</span>
                      </span>
                    </div>
                  </li>
                )}
                {filtered.map((mode) => {
                  const current = mode.id === draft.id;
                  return (
                    <li key={mode.id}>
                      <button
                        aria-current={current ? "true" : undefined}
                        className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-start outline-none motion-control hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring", current && "bg-accent")}
                        onClick={() => choose(mode)}
                        type="button"
                      >
                        <span aria-hidden="true" className="text-base leading-none">{mode.emoji}</span>
                        <span className="flex min-w-0 flex-1 flex-col">
                          <span className="flex items-center gap-1.5">
                            <span className="truncate font-medium text-sm">{mode.name}</span>
                            {mode.isDefault && <StarIcon aria-label="Default mode" className="size-3 shrink-0 fill-warning text-warning" />}
                            {mode.isBuiltin && <LockIcon aria-label="Built-in" className="size-2.5 shrink-0 text-muted-foreground" />}
                          </span>
                          <span className="truncate text-[0.65rem] text-muted-foreground">{mode.slug} · v{mode.version} · {mode.toolsCount ?? 0} tools</span>
                        </span>
                      </button>
                    </li>
                  );
                })}
                {filtered.length === 0 && <li className="px-2 py-3 text-muted-foreground text-xs">No mode matches “{query}”.</li>}
              </ul>
              <p className="border-t px-3 py-2 text-[0.62rem] text-muted-foreground">Default: {modes.find((m) => m.isDefault)?.name ?? "EDITH"}</p>
            </aside>

            <section className="flex min-w-0 flex-1 flex-col">
              <header className="flex items-start gap-3 border-b px-4 py-3">
                <span aria-hidden="true" className="flex size-10 shrink-0 items-center justify-center rounded-xl border bg-background text-xl">{draft.emoji}</span>
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate font-heading font-semibold text-base">{draft.name || "New mode"}</span>
                    {draft.isDefault && <span className="rounded-full bg-brand-soft px-1.5 py-px text-[0.6rem] text-brand">Default</span>}
                    {draft.isBuiltin && <span className="rounded-full bg-muted px-1.5 py-px text-[0.6rem] text-muted-foreground">Built-in</span>}
                    {draft.version > 0 && <span className="rounded-full bg-muted px-1.5 py-px text-[0.6rem] text-muted-foreground">v{draft.version}</span>}
                    {dirty && !readOnly && <span className="rounded-full bg-warning/15 px-1.5 py-px text-[0.6rem] text-warning-foreground">Unsaved</span>}
                  </p>
                  <p className="truncate text-muted-foreground text-xs">{draft.description || "No description yet."}</p>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <Button aria-label="Duplicate mode" disabled={busy !== null} onClick={() => void duplicate()} size="icon-sm" title="Duplicate" variant="ghost">
                    <CopyIcon />
                  </Button>
                  <Button aria-label="Delete mode" disabled={!canDelete || busy !== null} onClick={() => setConfirmDelete(true)} size="icon-sm" title={canDelete ? "Delete" : "Built-in and default modes cannot be deleted"} variant="ghost">
                    <Trash2Icon />
                  </Button>
                  <Button aria-label="Close modes" onClick={() => onOpenChange(false)} size="icon-sm" variant="ghost">
                    <XIcon />
                  </Button>
                </div>
              </header>

              {readOnly && (
                <p className="border-b bg-muted/30 px-4 py-1.5 text-[0.7rem] text-muted-foreground">
                  EDITH is managed in Settings: <Link className="underline hover:text-foreground" href="/settings/memory">charter &amp; memory</Link>, <Link className="underline hover:text-foreground" href="/settings/plugins">tools &amp; plugins</Link>, <Link className="underline hover:text-foreground" href="/settings/ai-providers">model &amp; providers</Link>, <Link className="underline hover:text-foreground" href="/settings/browser">browser</Link>. Duplicate only to create a separate mode.
                </p>
              )}

              <nav aria-label="Mode sections" className="flex shrink-0 gap-0.5 overflow-x-auto border-b px-2 py-1.5">
                {TABS.map((entry) => {
                  const Icon = entry.icon;
                  const active = entry.id === tab;
                  return (
                    <button aria-current={active ? "page" : undefined} className={cn("flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", active ? "bg-accent font-medium text-foreground" : "text-muted-foreground")} key={entry.id} onClick={() => setTab(entry.id)} type="button">
                      <Icon className="size-3.5" /> {entry.label}
                    </button>
                  );
                })}
              </nav>

              <div className="min-h-0 flex-1 overflow-y-auto">
                {tab === "details" && <DetailsTab mode={draft} onDefault={() => void makeDefault()} readOnly={readOnly} update={update} />}
                {tab === "prompt" && <ModePromptTab mode={draft} readOnly={readOnly} update={update} />}
                {tab === "tools" && <ModeToolsTab key={draft.id} mode={draft} readOnly={readOnly} update={update} />}
                {tab === "limits" && <ModeLimitsTab mode={draft} readOnly={readOnly} update={update} />}
                {tab === "history" && <ModeHistoryTab mode={draft} onChanged={onChanged} onRestored={(next) => setDraft(next)} readOnly={readOnly} />}
              </div>

              <footer className="flex shrink-0 items-center justify-between gap-2 border-t px-4 py-2.5">
                <p className="min-w-0 truncate text-[0.65rem] text-muted-foreground">
                  {draft.packsStart.length} from start · {draft.packsAllowed.length} on demand · {draft.coreTools.length} core tools
                </p>
                <div className="flex shrink-0 gap-2">
                  <Button onClick={() => onOpenChange(false)} variant="outline">Close</Button>
                  {!readOnly && (
                    <Button disabled={busy !== null || !dirty} onClick={() => void save()} variant="outline">
                      {busy === "save" ? "Saving…" : "Save"}
                    </Button>
                  )}
                  {readOnly && (
                    <Button disabled={busy !== null} onClick={() => void duplicate()} variant="outline">
                      <CopyIcon /> Duplicate to customise
                    </Button>
                  )}
                  <Button disabled={busy !== null} onClick={() => void use()}>Use in this chat</Button>
                </div>
              </footer>
            </section>
          </div>
        </div>
      </DialogPopup>

      <ConfirmDialog
        confirmLabel="Delete mode"
        description="Chats using this mode fall back to the default. This cannot be undone; versions are removed with it."
        destructive
        onConfirm={() => void remove()}
        onOpenChange={setConfirmDelete}
        open={confirmDelete}
        title={`Delete ${draft.name}?`}
      />

      <ConfirmDialog
        confirmLabel="Discard changes"
        description="Your edits to this mode have not been saved."
        destructive
        onConfirm={() => {
          if (pendingMode) {
            setDraft(pendingMode);
            setTab("details");
          }
          setPendingMode(null);
        }}
        onOpenChange={(open) => !open && setPendingMode(null)}
        open={!!pendingMode}
        title="Discard unsaved changes?"
      />
    </Dialog>
  );
}

function DetailsTab({ mode, update, onDefault, readOnly }: { mode: AgentModeDraft; update: (patch: Partial<AgentModeDraft>) => void; onDefault: () => void; readOnly: boolean }) {
  return (
    <fieldset className="flex flex-col gap-5 border-0 p-5" disabled={readOnly}>
      <div className="grid gap-3 sm:grid-cols-[5rem_1fr]">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium text-xs">Emoji</span>
          <Input aria-label="Mode emoji" className="text-center text-lg" maxLength={4} onChange={(e) => update({ emoji: e.target.value })} value={mode.emoji} />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium text-xs">Name</span>
          <Input onChange={(e) => update({ name: e.target.value })} placeholder="Coding" value={mode.name} />
        </label>
      </div>
      <label className="flex flex-col gap-1.5 text-sm">
        <span className="font-medium text-xs">Slug</span>
        <div className="flex items-center gap-1.5">
          <span className="shrink-0 rounded-md bg-muted px-2 py-1.5 font-mono text-muted-foreground text-xs">mode-</span>
          <Input className="font-mono text-xs" onChange={(e) => update({ slug: e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, "-") })} value={mode.slug} />
        </div>
        <span className="text-muted-foreground text-[0.65rem]">Used by chats and the API. Cannot reuse assistant, browser, worker or agent-*.</span>
      </label>
      <label className="flex flex-col gap-1.5 text-sm">
        <span className="font-medium text-xs">Description</span>
        <Textarea className="min-h-20" onChange={(e) => update({ description: e.target.value })} placeholder="One line the owner sees in the list and the header." rows={3} value={mode.description} />
      </label>
      <div className="flex items-start justify-between gap-4 rounded-xl border bg-muted/20 px-3 py-2.5">
        <div>
          <p className="font-medium text-sm">Default for new chats</p>
          <p className="text-muted-foreground text-xs">One mode is the default. The header arrows still switch any chat just for that chat.</p>
        </div>
        <Switch aria-label="Default for new chats" checked={mode.isDefault} disabled={mode.isDefault || readOnly || mode.id === 0} onCheckedChange={(on) => on && onDefault()} />
      </div>
      <div className="rounded-xl border border-dashed bg-muted/20 px-3 py-2.5 text-muted-foreground text-xs">
        <p className="font-medium text-foreground">What happens when this mode is used</p>
        <p className="mt-1">The base persona is kept; these instructions are appended. Only the selected packs, their allowed tools and the core tools above are offered. The chat’s permissions are clamped to <b className="text-foreground">{mode.autonomyCeiling.replace("_", " ")}</b>; the crew is capped at <b className="text-foreground">{mode.crewMax}</b>.</p>
      </div>
    </fieldset>
  );
}
