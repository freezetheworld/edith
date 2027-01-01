"use client";

import { ChevronRightIcon, FilePenLineIcon, PuzzleIcon, Undo2Icon } from "lucide-react";
import { memo, useState } from "react";
import { CodeBlock } from "@/components/rich/code-block";
import { toWebSource } from "@/components/sources-context";
import { WebSearch } from "@/components/ui/web-search";
import { FileCards } from "@/components/file-cards";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { AgentMessage } from "@/lib/agent";
import { diffStats } from "@/lib/code-changes";
import { cn } from "@/lib/utils";

const EDITS = new Set(["code_patch", "code_write"]);
/** Tools whose result is a file worth a card in the chat. */
const MAKES_FILE = new Set(["vault_write", "code_write"]);

/** A unified diff with added and removed lines coloured. Plain text, so nothing in it can run. */
export function DiffView({ text }: { text: string }) {
  return (
    <pre className="max-h-80 overflow-auto rounded-md border bg-muted/40 p-2 font-mono text-[0.7rem] leading-snug">
      {text.split("\n").map((line, i) => (
        <div
          className={cn("whitespace-pre-wrap break-all", line.startsWith("+") && !line.startsWith("+++") && "bg-success/15 text-success-foreground", line.startsWith("-") && !line.startsWith("---") && "bg-destructive/15 text-destructive-foreground", line.startsWith("@@") && "text-info-foreground")}
          // biome-ignore lint/suspicious/noArrayIndexKey: lines of a static diff never reorder
          key={i}
        >
          {line || " "}
        </div>
      ))}
    </pre>
  );
}

const TONE = { ok: "bg-muted-foreground/50", denied: "bg-warning", error: "bg-destructive" } as const;

function Step({ message, sessionId, undoPath, className, style }: { message: AgentMessage; sessionId?: number; undoPath?: string; className?: string; style?: React.CSSProperties }) {
  const [open, setOpen] = useState(false);
  const [undone, setUndone] = useState(false);
  const undo = async () => {
    if (!sessionId || !undoPath) return;
    try {
      await api(`/agent/sessions/${sessionId}/undo`, { method: "POST", body: { path: undoPath } });
      setUndone(true);
      notify("Edit undone", undoPath);
    } catch (error) {
      fail(error, "Could not undo");
    }
  };
  const status = message.data.status ?? "ok";
  const args = message.data.args && Object.keys(message.data.args).length ? JSON.stringify(message.data.args, null, 2) : "";
  const diff = message.data.diff;
  const changed = typeof message.data.args?.path === "string" ? message.data.args.path : "";
  const stats = diff ? diffStats(diff) : null;
  const detail = args || diff || message.data.preview;
  return (
    <li className={className} style={style}>
      <button
        aria-expanded={open}
        className={cn("flex w-full items-center gap-2 rounded-md py-0.5 text-start text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", status === "ok" ? "text-muted-foreground" : status === "denied" ? "text-warning-foreground" : "text-destructive-foreground")}
        disabled={!detail}
        onClick={() => setOpen(!open)}
        type="button"
      >
        <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", TONE[status])} />
        {message.data.name === "use" && status === "ok" && <PuzzleIcon aria-hidden="true" className="size-3 shrink-0 text-info-foreground" />}
        {message.data.tab && <code className="shrink-0 rounded bg-muted px-1 text-[0.65rem]">{message.data.tab}</code>}
        <span className="min-w-0 flex-1 truncate">{message.content.replace(new RegExp(`^${message.data.tab ?? "\\u0000"} · `), "")}</span>
        {message.data.ms !== undefined && <span className="shrink-0 tabular-nums opacity-70">{message.data.ms < 1000 ? `${message.data.ms} ms` : `${(message.data.ms / 1000).toFixed(1)} s`}</span>}
        {detail && <ChevronRightIcon className={cn("size-3 shrink-0 motion-control", open && "rotate-90")} />}
      </button>
      {message.data.name && MAKES_FILE.has(message.data.name) && status === "ok" && typeof message.data.args?.path === "string" && <FileCards className="ms-3.5 mt-1" compact paths={[message.data.args.path]} />}
      <div className={cn("grid transition-[grid-template-rows] duration-300 ease-out", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
        <div className="overflow-hidden">
          {open && (
            <div className="ms-3.5 mt-1 flex flex-col gap-1.5">
              {args && <CodeBlock lang="json" open={false} text={args} />}
              {diff ? (
                <div className="flex flex-col gap-1">
                  {changed && (
                    <div className="flex items-center gap-1.5 text-[0.68rem] text-muted-foreground">
                      <FilePenLineIcon className="size-3 shrink-0" />
                      <span className="min-w-0 truncate font-mono" title={changed}>
                        {changed}
                      </span>
                      {stats && (
                        <span className="shrink-0 font-mono tabular-nums">
                          <span className="text-success-foreground">+{stats.additions}</span>{" "}
                          <span className="text-destructive-foreground">−{stats.removals}</span>
                        </span>
                      )}
                    </div>
                  )}
                  <DiffView text={diff} />
                </div>
              ) : (
                message.data.preview && <CodeBlock lang="text" open={false} text={message.data.preview} />
              )}
              {undoPath && sessionId && (
                <Button className="w-fit" disabled={undone} onClick={() => void undo()} size="xs" variant="outline">
                  <Undo2Icon className="size-3" />
                  {undone ? "Undone" : `Undo the last edit to ${undoPath.split("/").pop()}`}
                </Button>
              )}
            </div>
          )}
        </div>
      </div>
    </li>
  );
}

/** A finished search or page read: the source cards, shown open and outside the folded steps so they are always in view. */
function SearchCard({ message }: { message: AgentMessage }) {
  const sources = message.data.sources ?? [];
  const query = typeof message.data.args?.query === "string" ? message.data.args.query : undefined;
  return (
    <WebSearch
      className="w-auto max-w-[560px]"
      // a page read is not a search: name it for what it did
      label={query ? undefined : `Read ${sources.length === 1 ? "1 page" : `${sources.length} pages`}`}
      query={query}
      sources={sources.map(toWebSource)}
    />
  );
}

/** A run of tool calls as one quiet line. Open while the agent is still working, folded once it has moved on. */
type StepsProps = { rows: AgentMessage[]; live: boolean; sessionId?: number };

function StepsView({ rows, live, sessionId }: StepsProps) {
  // Undo reverts a file's newest change, so only the newest edit of each file gets the button.
  const newest = new Map<string, number>();
  for (const r of rows) {
    const path = r.data.args?.path;
    if (r.data.name && EDITS.has(r.data.name) && r.data.status === "ok" && typeof path === "string") newest.set(path, r.id);
  }
  const [manual, setManual] = useState<boolean | null>(null);
  const open = manual ?? live;
  const total = rows.reduce((sum, r) => sum + (r.data.ms ?? 0), 0);
  const searches = rows.filter((r) => (r.data.sources?.length ?? 0) > 0);
  const failed = rows.filter((r) => r.data.status && r.data.status !== "ok").length;
  return (
    <div className="flex flex-col gap-0.5">
      <button aria-expanded={open} className="flex w-fit items-center gap-1 rounded-md text-muted-foreground text-xs outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setManual(!open)} type="button">
        <ChevronRightIcon className={cn("size-3 motion-control", open && "rotate-90")} />
        {rows.length === 1 ? "1 step" : `${rows.length} steps`}
        {total > 0 && ` · ${(total / 1000).toFixed(1)} s`}
        {failed > 0 && ` · ${failed} blocked or failed`}
      </button>
      <div className={cn("grid transition-[grid-template-rows] duration-300 ease-out", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
        <ul className="ms-1 flex flex-col overflow-hidden border-s ps-3">
          {rows.map((r, i) => (
            <Step className={open ? "anim-rise" : ""} key={r.id} message={r} sessionId={sessionId} style={{ "--d": `${Math.min(i, 8) * 45}ms` } as React.CSSProperties} undoPath={[...newest].find(([, id]) => id === r.id)?.[0]} />
          ))}
        </ul>
      </div>
      {searches.length > 0 && (
        <div className="mt-1 flex flex-col gap-1.5">
          {searches.map((r) => (
            <SearchCard key={r.id} message={r} />
          ))}
        </div>
      )}
    </div>
  );
}

/** A run of steps re-renders only when one of its rows (or whether it is live) changes, not when the chat around it does. */
export const Steps = memo(StepsView, (a, b) => a.live === b.live && a.sessionId === b.sessionId && a.rows.length === b.rows.length && a.rows.every((r, i) => r === b.rows[i]));
