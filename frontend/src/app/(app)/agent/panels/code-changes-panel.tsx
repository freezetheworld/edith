"use client";

// The Changes panel: one entry per file the chat (or one of its agents) edited, with the latest diff. It shows the
// current turn by default (a new user message resets it), with a history button for everything EDITH has changed.

import { ChevronRightIcon, CopyIcon, FileDiffIcon, FilePenLineIcon, FilePlus2Icon, HistoryIcon, Undo2Icon } from "lucide-react";
import { useMemo, useState } from "react";
import { Who } from "@/components/agent-filter";
import { copyText } from "@/components/rich/copy-button";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { type CodeChange, type CodeChangeKind, commonFolder, sinceTurn } from "@/lib/code-changes";
import { cn } from "@/lib/utils";
import { DiffView } from "../chat/steps";

const KIND: Record<CodeChangeKind, { label: string; icon: typeof FilePenLineIcon; tone: string }> = {
  created: { label: "Created", icon: FilePlus2Icon, tone: "text-success-foreground" },
  modified: { label: "Modified", icon: FilePenLineIcon, tone: "text-info-foreground" },
  undone: { label: "Undone", icon: Undo2Icon, tone: "text-muted-foreground" },
};

const short = (path: string, folder: string) => (folder && path.startsWith(folder) ? path.slice(folder.length) : path);

function Change({ change, folder, crew, defaultOpen, fresh, latest }: { change: CodeChange; folder: string; crew: boolean; defaultOpen: boolean; fresh: boolean; latest: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const style = KIND[change.kind];
  const Icon = style.icon;
  return (
    <li className={cn("rounded-lg border", latest ? "border-brand/40 bg-brand-soft/25" : fresh ? "border-info/25 bg-info/5" : "bg-background/40")}>
      <button
        aria-expanded={open}
        className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-start outline-none motion-control hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring"
        onClick={() => setOpen(!open)}
        type="button"
      >
        <ChevronRightIcon className={cn("size-3 shrink-0 text-muted-foreground motion-control", open && "rotate-90")} />
        <Icon className={cn("size-3.5 shrink-0", style.tone)} />
        <span className="min-w-0 flex-1 truncate font-mono text-xs" title={change.path}>
          {short(change.path, folder)}
        </span>
        {latest && <span className="shrink-0 rounded-full bg-brand/15 px-1.5 py-px font-medium text-[0.6rem] text-brand">Latest</span>}
        {fresh && !latest && <span aria-label="Changed this turn" className="size-1.5 shrink-0 rounded-full bg-info" />}
        {crew && <Who member={change.member} />}
        <span className={cn("shrink-0 text-[0.68rem]", style.tone)}>{style.label}</span>
        <span className="shrink-0 font-mono text-[0.68rem] tabular-nums">
          <span className="text-success-foreground">+{change.additions}</span>{" "}
          <span className="text-destructive-foreground">−{change.removals}</span>
        </span>
        {change.edits > 1 && <span className="shrink-0 text-[0.65rem] text-muted-foreground tabular-nums">{change.edits} edits</span>}
      </button>
      {open && (
        <div className="flex flex-col gap-1 px-2.5 pb-2.5">
          <div className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate font-mono text-[0.65rem] text-muted-foreground" title={change.path}>
              {short(change.path, folder)}
            </span>
            {change.diff && (
              <Button
                aria-label="Copy the diff"
                onClick={() => {
                  void copyText(change.diff).then((ok) => (ok ? notify("Diff copied") : fail("Could not copy the diff", "Clipboard unavailable")));
                }}
                size="icon-sm"
                variant="ghost"
              >
                <CopyIcon />
              </Button>
            )}
          </div>
          {change.diff ? <DiffView text={change.diff} /> : <p className="text-muted-foreground text-xs">No diff was stored for this change.</p>}
        </div>
      )}
    </li>
  );
}

export function CodeChangesBody({ changes, turnStartId }: { changes: CodeChange[]; turnStartId: number }) {
  const [history, setHistory] = useState(false);
  const current = useMemo(() => sinceTurn(changes, turnStartId), [changes, turnStartId]);
  const visible = history ? changes : current;
  const additions = visible.reduce((n, c) => n + c.additions, 0);
  const removals = visible.reduce((n, c) => n + c.removals, 0);
  const folder = commonFolder(visible.map((c) => c.path));
  const crew = new Set(visible.map((c) => c.member.key)).size > 1;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-2">
      <div className="flex items-center gap-2 px-1">
        <p className="min-w-0 flex-1 text-muted-foreground text-xs">
          {history ? "All changes" : "This turn"} · {visible.length} {visible.length === 1 ? "file" : "files"} ·{" "}
          <span className="text-success-foreground">+{additions}</span> <span className="text-destructive-foreground">−{removals}</span>
        </p>
        <Button
          aria-label={history ? "Show this turn only" : "Show every change in this chat"}
          aria-pressed={history}
          onClick={() => setHistory(!history)}
          size="icon-sm"
          title={history ? "Back to this turn" : "Show every change in this chat"}
          variant={history ? "secondary" : "ghost"}
        >
          <HistoryIcon />
        </Button>
      </div>
      {visible.length ? (
        <ul className="flex flex-col gap-1.5">
          {visible.map((change, index) => (
            <Change
              change={change}
              crew={crew}
              defaultOpen={index === 0}
              folder={folder}
              fresh={change.messageId > turnStartId}
              key={change.path}
              latest={index === 0}
            />
          ))}
        </ul>
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 py-8 text-center text-muted-foreground">
          <FileDiffIcon className="size-5" />
          <p className="text-xs">
            {history
              ? "EDITH has not changed any code in this chat yet."
              : changes.length
                ? `Nothing changed since your last message. ${changes.length} earlier ${changes.length === 1 ? "change is" : "changes are"} kept.`
                : "When EDITH edits code, each file and its diff shows up here."}
          </p>
          {!history && changes.length > 0 && (
            <Button onClick={() => setHistory(true)} size="xs" variant="outline">
              <HistoryIcon /> Show {changes.length} earlier {changes.length === 1 ? "change" : "changes"}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
