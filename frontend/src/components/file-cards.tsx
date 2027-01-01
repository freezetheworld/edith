"use client";

// Cards for the files in a piece of text (or a list of paths): the title, where it lives, a few lines of what is in it. Click one to
// read the whole file. A path that is not a real, showable file simply gets no card.

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { bytesLabel, type FileMeta, findFilePaths } from "@/lib/files";
import { cn } from "@/lib/utils";
import { FileIcon } from "./file-icon";
import { FileViewer } from "./file-viewer";

const cache = new Map<string, FileMeta | null>(); // path -> its card, or null when it is not a file we can show
const inflight = new Map<string, Promise<void>>();

function load(paths: string[]): Promise<void> {
  const fresh = paths.filter((p) => !cache.has(p) && !inflight.has(p));
  if (fresh.length) {
    const job = api<FileMeta[]>("/files/preview", { method: "POST", body: { paths: fresh } })
      .then((cards) => {
        for (const p of fresh) cache.set(p, cards.find((c) => c.path === p) ?? null);
      })
      .catch(() => {
        for (const p of fresh) cache.set(p, null);
      })
      .finally(() => {
        for (const p of fresh) inflight.delete(p);
      });
    for (const p of fresh) inflight.set(p, job);
  }
  return Promise.all(paths.map((p) => inflight.get(p)).filter(Boolean)).then(() => undefined);
}

export function FileCards({ text, paths, compact = false, className }: { text?: string; paths?: string[]; compact?: boolean; className?: string }) {
  const wanted = useMemo(() => (paths ?? findFilePaths(text ?? "")).join("\n"), [paths, text]);
  const [cards, setCards] = useState<FileMeta[]>([]);
  const [open, setOpen] = useState<FileMeta | null>(null);
  useEffect(() => {
    const list = wanted ? wanted.split("\n") : [];
    const pick = () => setCards(list.map((p) => cache.get(p)).filter((c): c is FileMeta => !!c));
    pick();
    if (!list.length) return;
    let live = true;
    void load(list).then(() => live && pick());
    return () => {
      live = false;
    };
  }, [wanted]);
  if (cards.length === 0) return null;
  return (
    <>
      <ul aria-label="Files" className={cn("flex flex-col gap-1.5", className)}>
        {cards.map((c) => (
          <li key={c.path}>
            <button
              className="anim-rise hover-lift flex w-full items-start gap-3 rounded-xl border bg-card/60 p-2.5 text-start outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => setOpen(c)}
              title={`Open ${c.path}`}
              type="button"
            >
              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-brand-soft text-brand">
                <FileIcon className="size-4.5" kind={c.kind} />
              </span>
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="truncate font-medium text-sm">{c.title}</span>
                <span className="truncate font-mono text-[0.68rem] text-muted-foreground">{c.path}</span>
                {!compact && c.preview && <span className="line-clamp-2 text-muted-foreground text-xs">{c.preview}</span>}
              </span>
              {!compact && (
                <span className="hidden shrink-0 flex-col items-end text-[0.65rem] text-muted-foreground tabular-nums sm:flex">
                  <span>{c.where === "vault" ? "Vault" : "Workspace"}</span>
                  <span>{bytesLabel(c.bytes)}</span>
                  <time dateTime={c.modified}>{new Date(c.modified).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</time>
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
      <FileViewer file={open} onClose={() => setOpen(null)} />
    </>
  );
}
