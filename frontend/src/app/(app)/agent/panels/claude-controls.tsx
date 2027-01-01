"use client";

// The Claude panel's controls (docs/50): the chat's own Claude settings as chips (model, effort, account, tier, plan,
// folder), the folder picker, and the list of past sessions with Resume and Fork.

import { CheckIcon, ChevronDownIcon, CornerLeftUpIcon, FolderIcon, GitForkIcon, HistoryIcon, NotebookPenIcon, PlayIcon } from "lucide-react";
import { useState } from "react";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Menu, MenuGroup, MenuGroupLabel, MenuPopup, MenuRadioGroup, MenuRadioItem, MenuTrigger } from "@/components/ui/menu";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import { useApi } from "@/hooks/use-api";
import { type ClaudeFolders, type ClaudePrefs, type ClaudeStatus, claudeFolders, resumeClaudeSession, setClaudePrefs } from "@/lib/claude";
import { cn } from "@/lib/utils";

const chip = "inline-flex h-6 max-w-44 shrink-0 items-center gap-1 rounded-md border px-1.5 text-[0.66rem] outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

export const MODEL_ALIASES = ["sonnet", "opus", "haiku"];

const TIER_HINT: Record<string, string> = {
  restricted: "Edits files in the folder; no shell, no web.",
  tests: "Edits files and runs the allowed test commands.",
  full: "Everything, without asking. Only in Yolo chats.",
};

type Option = { value: string; label: string; hint?: string; disabled?: boolean };

function ChipMenu({ label, title, value, options, onChange, disabled }: { label: React.ReactNode; title: string; value: string; options: Option[]; onChange: (v: string) => void; disabled?: boolean }) {
  return (
    <Menu>
      <MenuTrigger aria-label={title} className={chip} disabled={disabled} title={title}>
        <span className="truncate">{label}</span>
        <ChevronDownIcon className="size-3 shrink-0 opacity-60" />
      </MenuTrigger>
      <MenuPopup align="start" className="w-64">
        <MenuGroup>
          <MenuGroupLabel>{title}</MenuGroupLabel>
          <MenuRadioGroup onValueChange={(v) => onChange(String(v))} value={value}>
            {options.map((o) => (
              <MenuRadioItem closeOnClick disabled={o.disabled} key={o.value} value={o.value}>
                <span className="flex flex-col">
                  {o.label}
                  {o.hint && <span className="text-muted-foreground text-xs">{o.hint}</span>}
                </span>
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
        </MenuGroup>
      </MenuPopup>
    </Menu>
  );
}

type UsageRow = { id: string; windows: { label: string; percent: number; status: string }[] };

/** The 5-hour use of each Claude account, from the navbar's AI accounts data (docs/49). */
function useClaudeUsage(): Record<string, number> {
  const usage = useApi<{ accounts: UsageRow[] }>("/system/accounts", { pollMs: 120_000 });
  const out: Record<string, number> = {};
  for (const row of usage.data?.accounts ?? []) {
    if (!row.id.startsWith("claude-subscription")) continue;
    const name = row.id === "claude-subscription" ? "default" : row.id.slice("claude-subscription-".length);
    const five = row.windows.find((w) => w.label.startsWith("5-hour"));
    if (five) out[name] = five.percent;
  }
  return out;
}

const base = (path: string) => path.split("/").filter(Boolean).at(-1) ?? path;

type ToolbarProps = {
  chat: number;
  status: ClaudeStatus;
  busy: boolean;
  onChanged: (s: ClaudeStatus) => void;
  sessionsOpen: boolean;
  onSessionsOpen: (open: boolean) => void;
};

export function ClaudeToolbar({ chat, status, busy, onChanged, sessionsOpen, onSessionsOpen }: ToolbarProps) {
  const prefs = status.prefs;
  const usage = useClaudeUsage();
  const save = async (change: Partial<ClaudePrefs>) => {
    try {
      onChanged(await setClaudePrefs(chat, change));
    } catch (error) {
      fail(error, "Could not change Claude's settings");
    }
  };
  const modelLabel = prefs.model || "Default model";
  const tierChoices: Option[] = ["", "restricted", "tests", "full"].map((t) => ({
    value: t,
    label: t || "Owner default",
    hint: t ? (status.allowed_tiers.includes(t) ? TIER_HINT[t] : `${TIER_HINT[t]} Not allowed in this chat's autonomy.`) : "Settings → Claude tier, capped by this chat's autonomy.",
    disabled: Boolean(t) && !status.allowed_tiers.includes(t),
  }));
  const pct = (name: string) => (usage[name] !== undefined ? ` · ${Math.round(usage[name])}%` : "");
  const accountChoices: Option[] = [
    { value: "auto", label: `Auto (${status.next_account}${pct(status.next_account)})`, hint: "The active account; on a usage limit Claude moves to the next one." },
    ...status.accounts.map((a) => ({ value: a, label: `${a}${pct(a)}`, hint: "Only this account, even at its limit." })),
  ];
  return (
    <div className="flex flex-wrap items-center gap-1">
      <ModelPicker onPick={(model) => void save({ model })} value={prefs.model}>
        <span className="truncate">{modelLabel}</span>
      </ModelPicker>
      <ChipMenu
        label={prefs.effort ? `effort ${prefs.effort}` : "effort"}
        onChange={(effort) => void save({ effort })}
        options={[{ value: "", label: "Default" }, ...status.efforts.map((e) => ({ value: e, label: e }))]}
        title="Effort"
        value={prefs.effort}
      />
      <ChipMenu label={prefs.account === "auto" ? status.next_account : prefs.account} onChange={(account) => void save({ account })} options={accountChoices} title="Claude account" value={prefs.account} />
      <ChipMenu
        label={<span className={cn(status.tier === "full" && "text-warning-foreground")}>{status.tier}</span>}
        onChange={(tier) => void save({ tier })}
        options={tierChoices}
        title="Permission tier"
        value={prefs.tier}
      />
      <button aria-pressed={prefs.plan} className={cn(chip, prefs.plan && "border-brand/60 bg-brand/10 text-brand")} onClick={() => void save({ plan: !prefs.plan })} title="Plan mode: Claude reads and plans, and edits nothing" type="button">
        <NotebookPenIcon className="size-3" /> plan
      </button>
      <FolderPicker chat={chat} onPick={(cwd, extra) => void save(extra ? { add_dirs: [...prefs.add_dirs, cwd] } : { cwd })} status={status}>
        <FolderIcon className="size-3 shrink-0" />
        <span className="truncate">{base(prefs.cwd || status.workspace)}</span>
        {prefs.add_dirs.length > 0 && <span className="text-muted-foreground">+{prefs.add_dirs.length}</span>}
      </FolderPicker>
      <SessionsPicker busy={busy} chat={chat} onChanged={onChanged} onOpenChange={onSessionsOpen} open={sessionsOpen} status={status} />
    </div>
  );
}

function ModelPicker({ value, onPick, children }: { value: string; onPick: (m: string) => void; children: React.ReactNode }) {
  const [custom, setCustom] = useState("");
  const [open, setOpen] = useState(false);
  const pick = (m: string) => {
    onPick(m);
    setOpen(false);
  };
  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger aria-label="Model" className={chip} title="Model">
        {children}
        <ChevronDownIcon className="size-3 shrink-0 opacity-60" />
      </PopoverTrigger>
      <PopoverPopup align="start" className="w-60 p-1.5">
        <div className="flex flex-col">
          {["", ...MODEL_ALIASES].map((m) => (
            <button className="flex items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-accent" key={m || "default"} onClick={() => pick(m)} type="button">
              {m || "Default (owner setting)"}
              {value === m && <CheckIcon className="size-3" />}
            </button>
          ))}
          <form
            className="mt-1 flex gap-1 border-t pt-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              if (custom.trim()) pick(custom.trim());
            }}
          >
            <input aria-label="Model id" className="min-w-0 flex-1 rounded border bg-background px-1.5 py-1 font-mono text-[0.66rem]" onChange={(e) => setCustom(e.target.value)} placeholder="or a model id" value={custom} />
            <Button disabled={!custom.trim()} size="xs" type="submit">
              Use
            </Button>
          </form>
          {value && !MODEL_ALIASES.includes(value) && <span className="px-2 pt-1 font-mono text-[0.62rem] text-muted-foreground">now: {value}</span>}
        </div>
      </PopoverPopup>
    </Popover>
  );
}

function FolderPicker({ chat, status, onPick, children }: { chat: number; status: ClaudeStatus; onPick: (path: string, extra: boolean) => void; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<ClaudeFolders | null>(null);
  const go = async (path = "") => {
    try {
      setView(await claudeFolders(chat, path));
    } catch (error) {
      fail(error, "Could not list folders");
    }
  };
  const finish = (path: string, extra: boolean) => {
    onPick(path, extra);
    setOpen(false);
  };
  return (
    <Popover
      onOpenChange={(next) => {
        setOpen(next);
        if (next) void go(status.prefs.cwd || "");
      }}
      open={open}
    >
      <PopoverTrigger aria-label="Working folder" className={chip} title={`Working folder: ${status.prefs.cwd || status.workspace}`}>
        {children}
      </PopoverTrigger>
      <PopoverPopup align="start" className="w-80 p-2">
        <div className="flex flex-col gap-1.5 text-xs">
          <span className="truncate font-mono text-[0.66rem] text-muted-foreground" title={view?.path}>
            {view?.path ?? "…"}
          </span>
          <div className="flex max-h-56 flex-col overflow-y-auto rounded border">
            {view?.parent && (
              <button className="flex items-center gap-1.5 px-2 py-1 text-left hover:bg-accent" onClick={() => void go(view.parent ?? "")} type="button">
                <CornerLeftUpIcon className="size-3" /> ..
              </button>
            )}
            {view?.folders.map((f) => (
              <button className="flex items-center gap-1.5 truncate px-2 py-1 text-left hover:bg-accent" key={f.path} onClick={() => void go(f.path)} type="button">
                <FolderIcon className="size-3 shrink-0 text-muted-foreground" /> {f.name}
              </button>
            ))}
            {view && view.folders.length === 0 && <span className="px-2 py-1 text-muted-foreground">No sub-folders.</span>}
          </div>
          <div className="flex flex-wrap gap-1">
            <Button disabled={!view} onClick={() => view && finish(view.path, false)} size="xs">
              Work here
            </Button>
            <Button disabled={!view || view.path === (status.prefs.cwd || status.workspace)} onClick={() => view && finish(view.path, true)} size="xs" variant="outline">
              Also allow
            </Button>
            <Button onClick={() => finish("", false)} size="xs" variant="ghost">
              Workspace root
            </Button>
          </div>
          {status.prefs.add_dirs.length > 0 && (
            <div className="flex flex-col gap-0.5 border-t pt-1.5">
              <span className="text-muted-foreground">Also allowed</span>
              {status.prefs.add_dirs.map((d) => (
                <span className="flex items-center justify-between gap-2" key={d}>
                  <span className="truncate font-mono text-[0.64rem]">{d}</span>
                  <button className="text-muted-foreground hover:text-foreground" onClick={() => void setClaudePrefs(chat, { add_dirs: status.prefs.add_dirs.filter((x) => x !== d) }).then(() => setOpen(false))} type="button">
                    remove
                  </button>
                </span>
              ))}
            </div>
          )}
          <span className="text-[0.62rem] text-muted-foreground">Only folders inside the Agent workspace. A change starts Claude again on the next message.</span>
        </div>
      </PopoverPopup>
    </Popover>
  );
}

function SessionsPicker({ chat, status, busy, onChanged, open, onOpenChange: setOpen }: { chat: number; status: ClaudeStatus; busy: boolean; onChanged: (s: ClaudeStatus) => void; open: boolean; onOpenChange: (o: boolean) => void }) {
  const act = async (id: string, fork: boolean) => {
    try {
      onChanged(await resumeClaudeSession(chat, id, fork));
      setOpen(false);
    } catch (error) {
      fail(error, fork ? "Could not fork the session" : "Could not resume the session");
    }
  };
  const list = [...status.sessions].reverse();
  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger aria-label="Sessions" className={chip} title="Past Claude sessions">
        <HistoryIcon className="size-3" /> {status.sessions.length}
      </PopoverTrigger>
      <PopoverPopup align="end" className="w-96 p-1.5">
        <div className="flex max-h-80 flex-col overflow-y-auto">
          {list.length === 0 && <span className="px-2 py-2 text-muted-foreground text-xs">No Claude sessions in this chat yet.</span>}
          {list.map((s) => (
            <div className={cn("flex flex-col gap-1 rounded px-2 py-1.5 text-xs", s.current && "bg-accent/60")} key={s.session_id}>
              <span className="line-clamp-2">{s.first_prompt || <span className="text-muted-foreground">(no turns)</span>}</span>
              <span className="flex flex-wrap items-center gap-x-2 text-[0.62rem] text-muted-foreground">
                <code>{s.session_id.slice(0, 8)}</code>
                <span>{new Date(s.at).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" })}</span>
                <span>{s.turns} turns</span>
                <span>${s.cost_usd.toFixed(2)}</span>
                <span>{s.account}</span>
                <span className="truncate">{base(s.cwd)}</span>
                {s.fork_from && <span>fork of {s.fork_from.slice(0, 8)}</span>}
                {s.current && <span className="text-foreground">current</span>}
              </span>
              {s.turns > 0 && (
                <span className="flex gap-1">
                  {!s.current && (
                    <Button disabled={busy} onClick={() => void act(s.session_id, false)} size="xs" variant="outline">
                      <PlayIcon className="size-3" /> Resume
                    </Button>
                  )}
                  <Button disabled={busy} onClick={() => void act(s.session_id, true)} size="xs" variant="ghost">
                    <GitForkIcon className="size-3" /> Fork
                  </Button>
                </span>
              )}
            </div>
          ))}
        </div>
      </PopoverPopup>
    </Popover>
  );
}
