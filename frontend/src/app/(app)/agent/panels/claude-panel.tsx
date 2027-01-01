"use client";

// The Claude panel: the Claude Code session EDITH is talking to, live, with the owner able to say something to the same
// session. It reads the stored turns over HTTP and follows the run over the dashboard's existing event stream (the
// live-store slice filled by agent-events.tsx); it never opens its own EventSource.
//
// docs/50: as close to the CLI as the headless mode allows: the chat's own model, effort, account, tier, plan mode and
// folder (claude-controls.tsx); messages while Claude works go to a queue (or "Send now" interrupts); Esc interrupts;
// `/` lists slash commands; pasted images; past sessions with resume and fork.

import { ChevronRightIcon, ImageIcon, PlusIcon, SquareIcon, XIcon, ZapIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useActiveChatId, useClaude } from "@/components/agent-events";
import { ClaudeCodeWordmark, ClaudeSpark } from "@/components/icons/claude";
import { ConfirmDialog } from "@/components/kit";
import { RichText } from "@/components/rich/rich-text";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import {
  type ClaudeEvent,
  type ClaudeImage,
  type ClaudeQueued,
  type ClaudeStatus,
  type ClaudeTurn,
  killClaude,
  newClaudeSession,
  sayClaude,
  setClaudePrefs,
  stopClaude,
  unqueueClaude,
} from "@/lib/claude";
import { ClaudeToolbar, MODEL_ALIASES } from "./claude-controls";
import { cn } from "@/lib/utils";

const TURN_STATUS: Record<ClaudeTurn["status"], { label: string; className: string }> = {
  ok: { label: "ok", className: "text-muted-foreground" },
  error: { label: "failed", className: "text-destructive-foreground" },
  stopped: { label: "stopped", className: "text-warning-foreground" },
  timeout: { label: "timed out", className: "text-warning-foreground" },
  interrupted: { label: "interrupted", className: "text-warning-foreground" },
};

const statusOf = (status: string | undefined) => TURN_STATUS[(status as ClaudeTurn["status"]) ?? "ok"] ?? TURN_STATUS.ok;

function toolTarget(row: Extract<ClaudeEvent, { kind: "tool" }>): string {
  const input = row.input;
  const pick = (key: string) => (typeof input[key] === "string" ? (input[key] as string) : "");
  return pick("file_path") || pick("notebook_path") || pick("path") || pick("command") || pick("pattern") || pick("query") || "";
}

export function Rows({ rows, live = false }: { rows: ClaudeEvent[]; live?: boolean }) {
  const results = useMemo(() => new Map(rows.filter((r): r is Extract<ClaudeEvent, { kind: "tool_result" }> => r.kind === "tool_result").map((r) => [r.id, r])), [rows]);
  return (
    <div className="flex flex-col gap-1.5">
      {rows.map((row, index) => {
        const key = `${row.kind}-${index}-${row.kind === "tool" || row.kind === "tool_result" ? row.id : ""}`;
        if (row.kind === "tool_result" || row.kind === "subagent") return null; // sub-agent states are canvas nodes, not transcript rows
        if (row.kind === "text") return <RichText className="claude-prose text-[0.8rem]" key={key} source={row.text} />;
        if (row.kind === "thinking") {
          return (
            <details className="rounded-md border bg-background/40" key={key}>
              <summary className="cursor-pointer px-2 py-1 text-[0.68rem] text-muted-foreground">Thinking</summary>
              <div className="claude-prose whitespace-pre-wrap border-t px-2 py-1.5 text-[0.7rem] text-muted-foreground">{row.text}</div>
            </details>
          );
        }
        const result = results.get(row.id);
        return (
          <details className="rounded-md border bg-background/40" key={key}>
            <summary className="flex cursor-pointer items-center gap-1.5 px-2 py-1 text-[0.7rem]">
              <ChevronRightIcon className="size-3 shrink-0 text-muted-foreground" />
              <code className="rounded bg-muted px-1 font-mono text-[0.66rem]">{row.name}</code>
              <span className="min-w-0 truncate text-muted-foreground">{toolTarget(row)}</span>
              {result?.is_error && <span className="ms-auto shrink-0 text-destructive-foreground">error</span>}
            </summary>
            <div className="flex flex-col gap-1.5 border-t px-2 py-1.5">
              {Object.keys(row.input).length > 0 && (
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all font-mono text-[0.66rem] text-muted-foreground">{JSON.stringify(row.input, null, 2)}</pre>
              )}
              {result ? (
                <div className={cn("max-h-48 overflow-auto whitespace-pre-wrap break-words text-[0.7rem]", result.is_error ? "text-destructive-foreground" : "text-muted-foreground")}>{result.text}</div>
              ) : (
                live && <span className="text-[0.66rem] text-muted-foreground">running…</span>
              )}
            </div>
          </details>
        );
      })}
    </div>
  );
}

export function Prompt({ by, text }: { by: string; text: string }) {
  return (
    <div className="flex flex-col items-end gap-0.5">
      <span className="text-[0.6rem] font-medium tracking-wide text-muted-foreground uppercase">{by === "person" ? "You" : "EDITH"}</span>
      <div className="max-w-[85%] whitespace-pre-wrap rounded-lg rounded-ee-sm border bg-muted/50 px-2.5 py-1.5 text-xs">{text}</div>
    </div>
  );
}

export function TurnView({ turn }: { turn: ClaudeTurn }) {
  const status = statusOf(turn.status);
  const hasText = turn.events.some((event) => event.kind === "text" && event.text.trim());
  return (
    <li className="flex flex-col gap-2 border-b px-3 py-3 last:border-b-0">
      <Prompt by={turn.by} text={turn.images ? `${turn.prompt}\n[${turn.images} image${turn.images === 1 ? "" : "s"}]` : turn.prompt} />
      <Rows rows={turn.events} />
      {turn.result && !hasText && <RichText className="claude-prose text-[0.8rem]" source={turn.result} />}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.64rem] text-muted-foreground">
        <span className={status.className}>{status.label}</span>
        <span className="tabular-nums">{Math.round(turn.duration_ms / 1000)}s</span>
        <span className="tabular-nums">${turn.cost_usd.toFixed(2)}</span>
        {turn.files.length > 0 && <span className="min-w-0 truncate">files: {turn.files.join(", ")}</span>}
      </div>
    </li>
  );
}

export function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return <span className="tabular-nums">{Math.max(0, Math.round((now - since) / 1000))}s</span>;
}

const MAX_IMAGES = 4;
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;

/** The panel's own commands; everything else after `/` goes to Claude Code as it is. */
const LOCAL_COMMANDS: { name: string; hint: string }[] = [
  { name: "clear", hint: "start a new session" },
  { name: "model", hint: "/model opus · sonnet · haiku · an id · default" },
  { name: "effort", hint: "/effort low … max · default" },
  { name: "plan", hint: "plan mode on/off" },
  { name: "cost", hint: "what this chat's Claude has cost" },
  { name: "resume", hint: "past sessions: resume or fork" },
  { name: "kill", hint: "end Claude's process (it resumes on the next message)" },
];

function readImage(file: File): Promise<ClaudeImage> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = String(reader.result || "");
      resolve({ media_type: file.type, data: url.slice(url.indexOf(",") + 1) });
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

type ComposerProps = {
  chat: number;
  status: ClaudeStatus;
  busy: boolean;
  disabled: boolean;
  placeholder: string;
  onSent: () => void;
  onLocal: (name: string, arg: string) => boolean;
};

function Composer({ chat, status, busy, disabled, placeholder, onSent, onLocal }: ComposerProps) {
  const [text, setText] = useState("");
  const [images, setImages] = useState<ClaudeImage[]>([]);
  const [sending, setSending] = useState(false);
  const [pick, setPick] = useState(0);
  const slash = /^\/([\w:-]*)$/.exec(text);
  const commands = useMemo(() => {
    if (!slash) return [];
    const q = slash[1].toLowerCase();
    const own = LOCAL_COMMANDS.map((c) => ({ ...c, local: true }));
    const theirs = status.slash_commands.filter((c) => !own.some((o) => o.name === c)).map((c) => ({ name: c, hint: "Claude Code", local: false }));
    return [...own, ...theirs].filter((c) => c.name.toLowerCase().includes(q)).slice(0, 12);
  }, [slash, status.slash_commands]);

  const send = async (now = false) => {
    const prompt = text.trim();
    if ((!prompt && images.length === 0) || disabled || sending) return;
    const local = /^\/(\w+)(?:\s+(.*))?$/.exec(prompt);
    if (local && images.length === 0 && onLocal(local[1].toLowerCase(), (local[2] ?? "").trim())) {
      setText("");
      return;
    }
    setSending(true);
    try {
      const res = await sayClaude(chat, prompt, images, now);
      if (res.queued && !now) notify("Queued: Claude gets it when this turn ends");
      setText("");
      setImages([]);
      onSent();
    } catch (error) {
      fail(error, "Could not message Claude");
    } finally {
      setSending(false);
    }
  };

  const addFiles = async (files: File[]) => {
    const wanted = files.filter((f) => f.type.startsWith("image/"));
    if (wanted.length === 0) return;
    const ok = wanted.filter((f) => f.size <= MAX_IMAGE_BYTES).slice(0, MAX_IMAGES - images.length);
    if (ok.length < wanted.length) notify(`Up to ${MAX_IMAGES} images of 5 MB each`);
    try {
      const read = await Promise.all(ok.map(readImage));
      setImages((current) => [...current, ...read].slice(0, MAX_IMAGES));
    } catch (error) {
      fail(error, "Could not read the image");
    }
  };

  return (
    <form
      className="relative flex flex-col gap-1.5 border-t p-2"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        void addFiles(Array.from(e.dataTransfer.files));
      }}
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      {commands.length > 0 && (
        <div className="absolute inset-x-2 bottom-full mb-1 flex max-h-60 flex-col overflow-y-auto rounded-md border bg-popover p-1 shadow-md" role="listbox">
          {commands.map((c, i) => (
            <button
              aria-selected={i === pick}
              className={cn("flex items-baseline gap-2 rounded px-2 py-1 text-left text-xs", i === pick ? "bg-accent" : "hover:bg-accent")}
              key={`${c.local}-${c.name}`}
              onClick={() => setText(`/${c.name} `)}
              role="option"
              type="button"
            >
              <code className="font-mono">/{c.name}</code>
              <span className="truncate text-[0.66rem] text-muted-foreground">{c.hint}</span>
            </button>
          ))}
        </div>
      )}
      {images.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {images.map((img, i) => (
            <span className="relative" key={`${i}-${img.data.length}`}>
              {/* eslint-disable-next-line @next/next/no-img-element -- a local data: preview, nothing to optimise */}
              <img alt={`Pasted ${i + 1}`} className="size-12 rounded border object-cover" src={`data:${img.media_type};base64,${img.data}`} />
              <button aria-label="Remove image" className="absolute -end-1 -top-1 rounded-full border bg-background p-0.5" onClick={() => setImages((cur) => cur.filter((_, j) => j !== i))} type="button">
                <XIcon className="size-2.5" />
              </button>
            </span>
          ))}
        </div>
      )}
      <div className="flex items-end gap-1.5">
        <textarea
          aria-label="Message Claude Code"
          className="max-h-40 min-h-9 w-full resize-none rounded-md border bg-background px-2 py-1.5 text-xs outline-none placeholder:text-muted-foreground/70 focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
          disabled={disabled}
          onChange={(event) => {
            setText(event.target.value);
            setPick(0);
          }}
          onKeyDown={(event) => {
            if (commands.length > 0 && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
              event.preventDefault();
              setPick((p) => (p + (event.key === "ArrowDown" ? 1 : commands.length - 1)) % commands.length);
              return;
            }
            if (commands.length > 0 && event.key === "Tab") {
              event.preventDefault();
              setText(`/${commands[pick]?.name ?? ""} `);
              return;
            }
            if (event.key === "Escape" && busy) {
              event.preventDefault();
              void stopClaude(chat).catch((error) => fail(error, "Could not interrupt Claude"));
              return;
            }
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              if (commands.length > 0 && !text.includes(" ")) {
                const chosen = commands[pick];
                if (chosen && `/${chosen.name}` !== text) {
                  setText(`/${chosen.name} `);
                  return;
                }
              }
              void send(event.metaKey || event.ctrlKey ? busy : false);
            }
          }}
          onPaste={(event) => {
            const files = Array.from(event.clipboardData.files);
            if (files.some((f) => f.type.startsWith("image/"))) {
              event.preventDefault();
              void addFiles(files);
            }
          }}
          placeholder={placeholder}
          rows={1}
          value={text}
        />
        <label className="inline-flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-md border text-muted-foreground hover:bg-accent" title="Attach images">
          <ImageIcon className="size-3.5" />
          <input accept="image/png,image/jpeg,image/gif,image/webp" className="sr-only" disabled={disabled} multiple onChange={(e) => void addFiles(Array.from(e.target.files ?? []))} type="file" />
        </label>
        {busy && (
          <Button disabled={disabled || sending || (!text.trim() && images.length === 0)} onClick={() => void send(true)} size="sm" title="Interrupt Claude and send this now (Ctrl+Enter)" type="button" variant="outline">
            <ZapIcon className="size-3" /> Now
          </Button>
        )}
        <Button disabled={disabled || sending || (!text.trim() && images.length === 0)} size="sm" type="submit">
          {busy ? "Queue" : "Send"}
        </Button>
      </div>
    </form>
  );
}

function QueueChips({ chat, items, onChanged }: { chat: number; items: ClaudeQueued[]; onChanged: () => void }) {
  if (items.length === 0) return null;
  const remove = async (id: string) => {
    try {
      await unqueueClaude(chat, id);
    } catch (error) {
      fail(error, "Could not remove it");
    }
    onChanged();
  };
  const now = async (item: ClaudeQueued) => {
    try {
      await unqueueClaude(chat, item.id);
      await sayClaude(chat, item.prompt, [], true);
    } catch (error) {
      fail(error, "Could not send it now");
    }
    onChanged();
  };
  return (
    <div className="flex flex-col gap-1 border-t px-2 py-1.5">
      <span className="text-[0.6rem] font-medium tracking-wide text-muted-foreground uppercase">Queued · Claude gets these next</span>
      {items.map((item) => (
        <div className="flex items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-1 text-xs" key={item.id}>
          <span className="min-w-0 flex-1 truncate">{item.prompt || "(images)"}{item.images ? ` · ${item.images} image${item.images === 1 ? "" : "s"}` : ""}</span>
          {item.images === 0 && (
            <Button onClick={() => void now(item)} size="xs" title="Interrupt Claude and send this now" variant="ghost">
              <ZapIcon className="size-3" /> Now
            </Button>
          )}
          <Button aria-label="Remove from queue" onClick={() => void remove(item.id)} size="xs" variant="ghost">
            <XIcon className="size-3" />
          </Button>
        </div>
      ))}
    </div>
  );
}

/** Turns grouped by the Claude session they belong to, with a divider where the session changes. */
function Transcript({ turns, status }: { turns: ClaudeTurn[]; status: ClaudeStatus }) {
  const meta = useMemo(() => new Map(status.sessions.map((s) => [s.session_id, s])), [status.sessions]);
  const current = status.session?.session_id;
  return (
    <ol className="flex flex-col">
      {turns.map((turn, i) => {
        const divider = i === 0 || turns[i - 1].session_id !== turn.session_id;
        const s = meta.get(turn.session_id);
        return (
          <li className="contents" key={turn.n}>
            {divider && (
              <div className="flex items-center gap-2 border-b bg-muted/30 px-3 py-1 text-[0.6rem] text-muted-foreground">
                <span className="font-medium tracking-wide uppercase">Session {turn.session_id.slice(0, 8)}</span>
                {s && <span>{s.account}</span>}
                {s?.fork_from && <span>fork of {s.fork_from.slice(0, 8)}</span>}
                {turn.session_id === current && <span className="text-foreground">current</span>}
              </div>
            )}
            <ol>
              <TurnView turn={turn} />
            </ol>
          </li>
        );
      })}
    </ol>
  );
}

export function ClaudeBody() {
  const chat = useActiveChatId();
  const view = useApi<ClaudeStatus>(chat ? `/agent/sessions/${chat}/claude` : null);
  const [override, setOverride] = useState<ClaudeStatus | null>(null);
  const status = override && override.root === view.data?.root ? override : view.data;
  const live = useClaude(status?.root ?? null);
  const busy = live ? live.phase !== "end" : Boolean(status?.running);
  const [confirm, setConfirm] = useState(false);
  const [sessionsOpen, setSessionsOpen] = useState(false);
  const reload = view.reload;
  const lastPhase = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (live?.phase === "end" && lastPhase.current !== "end") {
      setOverride(null);
      reload();
    }
    lastPhase.current = live?.phase;
  }, [live?.phase, live?.n, reload]);

  if (!chat) {
    return <p className="px-6 py-8 text-center text-muted-foreground text-xs">Open a chat to see its Claude session.</p>;
  }
  if (view.error) {
    return <p className="px-6 py-8 text-center text-destructive-foreground text-xs">{view.error}</p>;
  }

  const turns = status?.turns ?? [];
  const tier = live?.tier || status?.tier || "restricted";
  const canSay = Boolean(status?.can_say) && tier !== "refused";
  const placeholder = !canSay ? "Read-only chat" : busy ? "Claude is working: Enter queues, Ctrl+Enter sends now, Esc interrupts" : "Ask Claude to do something, / for commands, paste images…";
  const since = status?.running?.at ?? live?.at;
  const livePrompt = live?.prompt || status?.running?.prompt || "";
  const liveBy = live?.by || status?.running?.by || "edith";
  const queue = live?.queue ?? status?.queue ?? [];
  const changed = (next: ClaudeStatus) => setOverride(next);

  const newSession = async () => {
    try {
      await newClaudeSession(chat);
      setOverride(null);
      await reload();
    } catch (error) {
      fail(error, "Could not start a new session");
    }
  };

  const stop = async () => {
    try {
      await stopClaude(chat);
    } catch (error) {
      fail(error, "Could not interrupt Claude");
    }
  };

  const kill = async () => {
    try {
      await killClaude(chat);
      await reload();
    } catch (error) {
      fail(error, "Could not end Claude's process");
    }
  };

  const local = (name: string, arg: string): boolean => {
    const save = (change: Parameters<typeof setClaudePrefs>[1], done: string) =>
      void setClaudePrefs(chat, change)
        .then((next) => {
          changed(next);
          notify(done);
        })
        .catch((error) => fail(error, "Could not change Claude's settings"));
    if (name === "clear" || name === "new") {
      setConfirm(true);
      return true;
    }
    if (name === "model") {
      const model = arg === "default" ? "" : arg;
      if (!arg) return false;
      save({ model }, `Model: ${model || "default"}${MODEL_ALIASES.includes(model) || !model ? "" : " (custom id)"}`);
      return true;
    }
    if (name === "effort" && arg) {
      save({ effort: arg === "default" ? "" : arg }, `Effort: ${arg}`);
      return true;
    }
    if (name === "plan") {
      const on = arg ? arg === "on" : !status?.prefs.plan;
      save({ plan: on }, on ? "Plan mode on: Claude plans and edits nothing" : "Plan mode off");
      return true;
    }
    if (name === "cost") {
      notify(`Claude in this chat: $${(status?.total_cost_usd ?? 0).toFixed(2)} over ${turns.length} turns`);
      return true;
    }
    if (name === "resume") {
      setSessionsOpen(true);
      return true;
    }
    if (name === "kill") {
      void kill();
      return true;
    }
    return false;
  };

  return (
    <div className="claude-theme flex min-h-0 flex-1 flex-col bg-background text-foreground">
      <div className="flex flex-col gap-1.5 border-b px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <ClaudeSpark className="size-4 shrink-0" />
          <span className="min-w-0 truncate font-medium">{live?.model || status?.model || "Claude Code"}</span>
          <span className="text-muted-foreground tabular-nums">
            {turns.length} turn{turns.length === 1 ? "" : "s"}
          </span>
          <span className="text-muted-foreground tabular-nums">${(status?.total_cost_usd ?? 0).toFixed(2)}</span>
          {status?.live_process && <span className="text-[0.62rem] text-muted-foreground" title="Claude's process is up: the next message starts at once">● live</span>}
          <span className="ms-auto flex shrink-0 items-center gap-1">
            {busy && (
              <>
                <Button onClick={() => void stop()} size="xs" title="Interrupt (Esc): the session stays" variant="outline">
                  <SquareIcon className="size-3" /> Interrupt
                </Button>
                <Button onClick={() => void kill()} size="xs" title="End Claude's process if it hangs" variant="ghost">
                  Kill
                </Button>
              </>
            )}
            <Button disabled={busy || turns.length === 0} onClick={() => setConfirm(true)} size="xs" variant="outline">
              <PlusIcon className="size-3" /> New session
            </Button>
          </span>
        </div>
        {status && <ClaudeToolbar busy={busy} chat={chat} onChanged={changed} onSessionsOpen={setSessionsOpen} sessionsOpen={sessionsOpen} status={status} />}
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {turns.length === 0 && !busy ? (
          <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
            <ClaudeCodeWordmark className="h-5 w-auto text-foreground" />
            <p className="text-muted-foreground text-xs">No Claude turns in this chat yet. Ask it something below, or let EDITH hand it a task.</p>
          </div>
        ) : (
          status && <Transcript status={status} turns={turns} />
        )}

        {busy && (
          <div className="flex flex-col gap-2 border-t bg-brand/5 px-3 py-3">
            <Prompt by={liveBy} text={livePrompt} />
            <div aria-live="polite" className="flex items-center gap-2 text-[0.68rem] text-muted-foreground">
              <span aria-hidden="true" className="size-1.5 rounded-full bg-brand motion-safe:animate-pulse" />
              Claude is working…
              {since !== undefined && <Elapsed since={since} />}
            </div>
            <Rows live rows={live?.rows ?? []} />
          </div>
        )}
      </div>

      <QueueChips chat={chat} items={queue} onChanged={reload} />
      {status && <Composer busy={busy} chat={chat} disabled={!canSay} onLocal={local} onSent={reload} placeholder={placeholder} status={status} />}
      <ConfirmDialog
        confirmLabel="New session"
        description="Claude forgets the current conversation and starts fresh. The turns already here stay in the panel, and the old session can be resumed from the sessions list."
        onConfirm={newSession}
        onOpenChange={setConfirm}
        open={confirm}
        title="Start a new Claude session?"
      />
    </div>
  );
}
