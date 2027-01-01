"use client";

// The Vault (docs/52): EDITH's notes, playbooks, lessons and mission boards as plain markdown files the owner keeps.
// One frame, three panes: the files (filter, the charter pinned, folders with counts), the file read as a document or
// edited in place, and its history as a timeline. `/vault#notes/x.md` opens a file (the command palette links here).

import { ChevronRightIcon, DownloadIcon, FilePlusIcon, FilesIcon, HistoryIcon, PencilIcon, ScrollTextIcon, SearchIcon, Trash2Icon, XIcon } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ConfirmDialog, Timestamp } from "@/components/kit";
import { RichText } from "@/components/rich/rich-text";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type Version = { rev: string; date: string; message: string };

const CHARTER = "CHARTER.md";

/** What each top folder holds, in the owner's words. Unknown folders show their own name. */
const FOLDERS: Record<string, { title: string; about: string }> = {
  skills: { title: "Playbooks", about: "How-tos EDITH wrote from tasks that worked" },
  learned: { title: "Lessons", about: "What she learned from mistakes and your corrections" },
  notes: { title: "Notes", about: "People, places and things worth remembering" },
  missions: { title: "Missions", about: "Mission boards and their tickets" },
  packs: { title: "Packs", about: "Capability packs and their scripts" },
  "": { title: "Top level", about: "The charter, lineage and voice" },
};

const top = (path: string) => (path.includes("/") ? path.slice(0, path.indexOf("/")) : "");
const fileName = (path: string) => (path.split("/").pop() ?? path).replace(/\.md$/, "");
const folderInfo = (key: string) => FOLDERS[key] ?? { title: key, about: "" };

function readHash(): string {
  return typeof window === "undefined" ? "" : decodeURIComponent(window.location.hash.slice(1));
}

export function VaultView() {
  const files = useApi<string[]>("/vault/files");
  const [path, setPath] = useState("");
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("notes/");
  const [dirty, setDirty] = useState(false);
  const [pane, setPane] = useState<"files" | "history" | null>(null); // narrow screens

  const choose = useCallback(
    (next: string) => {
      if (dirty && next !== path && !window.confirm("Leave without saving your changes?")) return;
      setDirty(false);
      setPath(next);
      setPane(null);
      if (next) setOpen((cur) => new Set(cur).add(top(next)));
      window.history.replaceState(null, "", next ? `#${encodeURIComponent(next).replace(/%2F/g, "/")}` : window.location.pathname);
    },
    [dirty, path],
  );

  useEffect(() => {
    const sync = () => {
      const want = readHash();
      setPath(want);
      if (want) setOpen((cur) => new Set(cur).add(top(want)));
    };
    const first = setTimeout(sync, 0);
    window.addEventListener("hashchange", sync);
    return () => {
      clearTimeout(first);
      window.removeEventListener("hashchange", sync);
    };
  }, []);

  const groups = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const out = new Map<string, string[]>();
    for (const f of files.data ?? []) {
      if (f === CHARTER || (q && !f.toLowerCase().includes(q))) continue;
      const key = top(f);
      out.set(key, [...(out.get(key) ?? []), f]);
    }
    const order = ["skills", "learned", "notes", "missions", "packs"];
    const rank = (k: string) => (k === "" ? 99 : order.includes(k) ? order.indexOf(k) : 50);
    return [...out.entries()].sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
  }, [files.data, filter]);

  const create = async () => {
    const raw = newName.trim();
    if (!raw || raw.endsWith("/")) return;
    const full = /\.(md|txt)$/.test(raw) ? raw : `${raw}.md`;
    try {
      await api("/vault/file", { method: "PUT", body: { path: full, content: `# ${fileName(full)}\n\n` } });
      setCreating(false);
      setNewName("notes/");
      files.reload();
      choose(full);
    } catch (error) {
      fail(error, "Could not create the file");
    }
  };

  const total = files.data?.length ?? 0;
  const filtering = filter.trim().length > 0;

  const tree = (
    <nav aria-label="Vault files" className="flex min-h-0 flex-col">
      <div className="flex items-center gap-2 px-3 pt-3 pb-2">
        <h1 className="font-heading font-semibold text-lg">Vault</h1>
        <span className="text-muted-foreground text-xs tabular-nums">{files.data ? `${total} files` : ""}</span>
        <Button aria-label="New file" className="ms-auto" onClick={() => setCreating((v) => !v)} size="icon-sm" title="New file" variant="ghost">
          <FilePlusIcon />
        </Button>
      </div>
      {creating && (
        <form
          className="flex gap-1 px-3 pb-2"
          onSubmit={(e) => {
            e.preventDefault();
            void create();
          }}
        >
          <Input aria-label="New file path" autoFocus onChange={(e) => setNewName(e.target.value)} placeholder="notes/new-note" size="sm" value={newName} />
          <Button size="sm" type="submit">
            Create
          </Button>
        </form>
      )}
      <label className="mx-3 mb-2 flex items-center gap-2 rounded-md border bg-background px-2 focus-within:ring-2 focus-within:ring-ring">
        <SearchIcon className="size-3.5 shrink-0 text-muted-foreground" />
        <input aria-label="Filter files" className="h-8 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground" onChange={(e) => setFilter(e.target.value)} placeholder="Find a file" value={filter} />
        {filtering && (
          <button aria-label="Clear filter" onClick={() => setFilter("")} type="button">
            <XIcon className="size-3.5 text-muted-foreground" />
          </button>
        )}
      </label>
      <div className="min-h-0 flex-1 overflow-y-auto px-1.5 pb-3">
        {files.loading && <Skeleton className="mx-1.5 h-40" />}
        {!filtering && (
          <FileButton active={path === CHARTER} onClick={() => choose(CHARTER)}>
            <ScrollTextIcon className="size-3.5 shrink-0" />
            <span className="truncate">Charter</span>
          </FileButton>
        )}
        {groups.map(([key, list]) => {
          const info = folderInfo(key);
          const expanded = filtering || open.has(key);
          return (
            <div className="mt-1" key={key || "root"}>
              <button
                aria-expanded={expanded}
                className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-1 text-start text-muted-foreground text-xs outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
                onClick={() =>
                  setOpen((cur) => {
                    const next = new Set(cur);
                    if (next.has(key)) next.delete(key);
                    else next.add(key);
                    return next;
                  })
                }
                type="button"
              >
                <ChevronRightIcon className={cn("size-3 shrink-0 transition-transform motion-reduce:transition-none", expanded && "rotate-90")} />
                <span className="font-medium">{info.title}</span>
                <span className="ms-auto tabular-nums">{list.length}</span>
              </button>
              {expanded && (
                <div className="ms-3 border-s ps-1.5">
                  {list.map((f) => {
                    const rest = key ? f.slice(key.length + 1) : f;
                    const sub = rest.includes("/") ? rest.slice(0, rest.lastIndexOf("/") + 1) : "";
                    return (
                      <FileButton active={path === f} key={f} onClick={() => choose(f)} title={f}>
                        <span className="truncate">
                          {sub && <span className="text-muted-foreground">{sub}</span>}
                          {fileName(f)}
                        </span>
                      </FileButton>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
        {filtering && groups.length === 0 && <p className="px-2 py-3 text-muted-foreground text-sm">No file names match “{filter.trim()}”.</p>}
      </div>
    </nav>
  );

  return (
    <div className="flex h-[calc(100dvh-3rem)] min-h-0 flex-col p-2 sm:p-3">
      {files.error && <LoadError message={files.error} onRetry={files.reload} title="The vault could not be read" />}
      <div className="relative grid min-h-0 flex-1 overflow-hidden rounded-xl border bg-card lg:grid-cols-[17rem_minmax(0,1fr)]">
        <aside className={cn("min-h-0 border-e bg-card max-lg:absolute max-lg:inset-y-0 max-lg:start-0 max-lg:z-20 max-lg:w-72 max-lg:shadow-lg", pane === "files" ? "flex flex-col" : "max-lg:hidden flex flex-col")}>{tree}</aside>
        {path ? (
          <FileView
            key={path}
            onDeleted={() => {
              files.reload();
              choose("");
            }}
            onDirty={setDirty}
            onSaved={files.reload}
            onShowFiles={() => setPane(pane === "files" ? null : "files")}
            path={path}
          />
        ) : (
          <Home folders={groups} onFolder={(key) => setOpen((cur) => new Set(cur).add(key))} onShowFiles={() => setPane(pane === "files" ? null : "files")} total={total} />
        )}
      </div>
    </div>
  );
}

function FileButton({ active, onClick, title, children }: { active: boolean; onClick: () => void; title?: string; children: React.ReactNode }) {
  return (
    <button
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-start text-sm outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring",
        active && "bg-accent font-medium before:absolute before:inset-y-1 before:-start-1.5 before:w-0.5 before:rounded-full before:bg-brand",
      )}
      onClick={onClick}
      title={title}
      type="button"
    >
      {children}
    </button>
  );
}

function Home({ folders, total, onFolder, onShowFiles }: { folders: [string, string[]][]; total: number; onFolder: (key: string) => void; onShowFiles: () => void }) {
  const charter = useApi<{ text: string }>("/vault/charter");
  return (
    <div className="min-h-0 overflow-y-auto">
      <div className="flex items-center gap-2 border-b px-4 py-2 lg:hidden">
        <Button onClick={onShowFiles} size="sm" variant="outline">
          <FilesIcon /> Files
        </Button>
      </div>
      <article className="mx-auto flex max-w-[68ch] flex-col gap-10 px-5 py-10">
        {charter.loading && <Skeleton className="h-64" />}
        {charter.data && <RichText className="text-[0.95rem] leading-7" source={charter.data.text} />}
        <section aria-label="What is in the vault" className="flex flex-col">
          <h2 className="mb-2 font-heading font-semibold text-base">In the vault</h2>
          <p className="mb-4 text-muted-foreground text-sm">
            {total} plain markdown files, each saved with its history. They are yours: readable without EDITH, and part of every backup.
          </p>
          <ul className="flex flex-col divide-y border-y">
            {folders.map(([key, list]) => {
              const info = folderInfo(key);
              return (
                <li key={key || "root"}>
                  <button className="flex w-full items-baseline gap-3 py-2.5 text-start outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring" onClick={() => onFolder(key)} type="button">
                    <span className="w-24 shrink-0 font-medium text-sm">{info.title}</span>
                    <span className="min-w-0 flex-1 truncate text-muted-foreground text-sm">{info.about}</span>
                    <span className="shrink-0 text-muted-foreground text-sm tabular-nums">{list.length}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          <div className="mt-5">
            <Button render={<a download href="/api/v1/vault/export" />} size="sm" variant="outline">
              <DownloadIcon /> Download the vault
            </Button>
          </div>
        </section>
      </article>
    </div>
  );
}

type FileViewProps = { path: string; onSaved: () => void; onDeleted: () => void; onDirty: (d: boolean) => void; onShowFiles: () => void };

function FileView({ path, onSaved, onDeleted, onDirty, onShowFiles }: FileViewProps) {
  const file = useApi<{ content: string }>(`/vault/file?path=${encodeURIComponent(path)}`);
  const history = useApi<Version[]>(`/vault/history?path=${encodeURIComponent(path)}`);
  const [text, setText] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [old, setOld] = useState<(Version & { content: string }) | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const saved = file.data?.content ?? "";
  const value = text ?? saved;
  const dirty = text !== null && text !== saved;
  const isCharter = path === CHARTER;
  const folders = path.split("/").slice(0, -1);
  const last = history.data?.[0];

  useEffect(() => onDirty(dirty), [dirty, onDirty]);

  const save = async () => {
    try {
      await api("/vault/file", { method: "PUT", body: { path, content: value } });
      setText(null);
      setEditing(false);
      file.reload();
      history.reload();
      onSaved();
      notify("Saved");
    } catch (error) {
      fail(error, "Could not save");
    }
  };

  const show = async (v: Version) => {
    try {
      const { content } = await api<{ content: string }>(`/vault/version?path=${encodeURIComponent(path)}&rev=${v.rev}`);
      setOld({ ...v, content });
      setShowHistory(false);
    } catch (error) {
      fail(error, "Could not open that version");
    }
  };

  return (
    <div
      className="grid min-h-0 lg:grid-cols-[minmax(0,1fr)_15rem]"
      onKeyDown={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "s") {
          e.preventDefault();
          if (dirty) void save();
        }
      }}
    >
      <div className="flex min-h-0 flex-col">
        <header className="flex flex-wrap items-center gap-2 border-b px-4 py-2">
          <Button aria-label="Files" className="lg:hidden" onClick={onShowFiles} size="icon-sm" variant="outline">
            <FilesIcon />
          </Button>
          <div className="flex min-w-0 flex-1 flex-col">
            <span className="truncate text-muted-foreground text-xs">{isCharter ? "The rules EDITH reads every turn" : folders.length ? folders.map((f, i) => (i === 0 ? folderInfo(f).title : f)).join(" / ") : "Top level"}</span>
            <span className="flex items-baseline gap-2">
              <h2 className="truncate font-heading font-semibold text-base">{isCharter ? "Charter" : fileName(path)}</h2>
              {dirty && <span className="shrink-0 text-brand text-xs">Unsaved</span>}
              {!dirty && last && (
                <span className="shrink-0 text-muted-foreground text-xs">
                  saved <Timestamp iso={last.date} />
                </span>
              )}
            </span>
          </div>
          {editing ? (
            <>
              <Button
                onClick={() => {
                  if (dirty && !window.confirm("Discard your changes?")) return;
                  setText(null);
                  setEditing(false);
                }}
                size="sm"
                variant="ghost"
              >
                Cancel
              </Button>
              <Button disabled={!dirty} onClick={() => void save()} size="sm" title="Save (Ctrl+S)">
                Save
              </Button>
            </>
          ) : (
            <Button
              onClick={() => {
                setOld(null);
                setEditing(true);
              }}
              size="sm"
              variant="outline"
            >
              <PencilIcon /> Edit
            </Button>
          )}
          <Button aria-label="History" className="lg:hidden" onClick={() => setShowHistory((v) => !v)} size="icon-sm" variant="outline">
            <HistoryIcon />
          </Button>
          {!isCharter && (
            <Button aria-label="Delete file" onClick={() => setDeleting(true)} size="icon-sm" title="Delete file" variant="ghost">
              <Trash2Icon />
            </Button>
          )}
        </header>

        {old && (
          <div className="flex flex-wrap items-center gap-2 border-b bg-muted/40 px-4 py-2 text-sm" role="status">
            <HistoryIcon className="size-4 text-muted-foreground" />
            <span className="min-w-0 flex-1">
              You are reading the version from <Timestamp absolute iso={old.date} />.
            </span>
            <Button onClick={() => setOld(null)} size="sm" variant="ghost">
              Back to the current one
            </Button>
            <Button
              onClick={() => {
                setText(old.content);
                setOld(null);
                setEditing(true);
              }}
              size="sm"
              variant="outline"
            >
              Restore into the editor
            </Button>
          </div>
        )}

        {file.error && (
          <div className="p-4">
            <LoadError message={file.error} onRetry={file.reload} title="This file could not be opened" />
          </div>
        )}
        {editing ? (
          <Textarea aria-label={`Contents of ${path}`} autoFocus className="min-h-0 flex-1 resize-none rounded-none border-0 px-6 py-5 font-mono text-[0.8rem] leading-6 focus-visible:ring-0" onChange={(e) => setText(e.target.value)} value={value} />
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto">
            {file.loading && !old ? (
              <Skeleton className="mx-auto mt-10 h-64 max-w-[68ch]" />
            ) : (
              <article className="mx-auto max-w-[68ch] px-5 py-8">
                <RichText className="text-[0.95rem] leading-7" source={old ? old.content : value} />
              </article>
            )}
          </div>
        )}
      </div>

      <aside className={cn("min-h-0 overflow-y-auto border-s bg-card px-3 py-3 max-lg:absolute max-lg:inset-y-0 max-lg:end-0 max-lg:z-20 max-lg:w-64 max-lg:shadow-lg", !showHistory && "max-lg:hidden")} aria-label="History">
        <h3 className="mb-3 font-medium text-sm">History</h3>
        {history.loading && <Skeleton className="h-24" />}
        {history.data?.length === 0 && <p className="text-muted-foreground text-sm">Not saved yet.</p>}
        <ol className="relative flex flex-col">
          {history.data?.map((v, i) => {
            const current = i === 0;
            const selected = old ? old.rev === v.rev : current;
            return (
              <li className="relative ps-5" key={v.rev}>
                {i < (history.data?.length ?? 0) - 1 && <span aria-hidden="true" className="absolute start-[5px] top-3 bottom-0 w-px bg-border" />}
                <span aria-hidden="true" className={cn("absolute start-0 top-1.5 size-[11px] rounded-full border-2 bg-card", selected ? "border-brand bg-brand" : "border-muted-foreground/40")} />
                <button className={cn("flex w-full flex-col rounded-md px-1.5 py-1 pb-3 text-start outline-none hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring")} onClick={() => (current ? setOld(null) : void show(v))} type="button">
                  <span className="text-sm">{current ? "Current version" : <Timestamp iso={v.date} />}</span>
                  <span className="text-muted-foreground text-xs">
                    <Timestamp absolute iso={v.date} />
                  </span>
                  {v.message.startsWith("Create") && <span className="text-muted-foreground text-xs">Created</span>}
                </button>
              </li>
            );
          })}
        </ol>
      </aside>

      <ConfirmDialog
        confirmLabel="Delete file"
        description="The file leaves the vault. Its history is kept, so it can be brought back."
        destructive
        facts={[{ label: "File", value: path }]}
        onConfirm={async () => {
          await api(`/vault/file?path=${encodeURIComponent(path)}`, { method: "DELETE" });
          notify(`Deleted ${fileName(path)}`);
          onDeleted();
        }}
        onOpenChange={setDeleting}
        open={deleting}
        title="Delete file"
      />
    </div>
  );
}
