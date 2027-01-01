"use client";

import { FolderOpenIcon, HomeIcon, LaptopIcon, RotateCcwIcon } from "lucide-react";
import { useState } from "react";
import { StatusDot } from "@/components/kit";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";

type Workspace = {
  root: string;
  exists: boolean;
  writable: boolean;
  default: string;
  home: string;
  can_reset: boolean;
};

export function WorkspaceSettingsView() {
  const workspace = useApi<Workspace>("/code/workspace");
  const [path, setPath] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const w = workspace.data;

  const save = async (next: string) => {
    setBusy(true);
    try {
      await api<Workspace>("/code/workspace", { method: "PUT", body: { path: next } });
      workspace.reload();
      setPath(null);
      notify("Workspace saved. New code tools use it immediately.");
    } catch (error) {
      fail(error, "Could not save the workspace");
    } finally {
      setBusy(false);
    }
  };

  const reset = async () => {
    setBusy(true);
    try {
      await api<Workspace>("/code/workspace", { method: "DELETE" });
      workspace.reload();
      setPath(null);
      notify("Workspace reset to the default.");
    } catch (error) {
      fail(error, "Could not reset the workspace");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-8">
      <section className="flex flex-col gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">Agent workspace</h2>
          <p className="max-w-2xl text-muted-foreground text-sm">
            The one folder EDITH&apos;s code tools may read and write. <code className="text-xs">code_read</code>,{" "}
            <code className="text-xs">code_search</code>, <code className="text-xs">code_patch</code>,{" "}
            <code className="text-xs">code_write</code> and <code className="text-xs">code_run</code> all start here.
            Paths outside it, secrets folders and <code className="text-xs">.env</code> files are refused.
          </p>
        </div>

        {workspace.error && <LoadError message={workspace.error} onRetry={workspace.reload} title="Workspace unavailable" />}

        {w && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card p-4">
            <StatusDot className="size-2.5" live={w.exists} tone={w.exists ? (w.writable ? "success" : "warning") : "danger"} />
            <div className="flex min-w-0 flex-1 flex-col">
              <span className="truncate font-medium text-sm">{w.root}</span>
              <span className="text-muted-foreground text-xs">
                {!w.exists
                  ? "This folder does not exist."
                  : w.writable
                    ? "Ready: the code tools can read and write here."
                    : "The folder exists but is not writable by this process."}
              </span>
            </div>
            {w.can_reset && (
              <Button disabled={busy} onClick={() => void reset()} size="sm" variant="outline">
                <RotateCcwIcon /> Reset to default
              </Button>
            )}
          </div>
        )}

        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (path !== null) void save(path);
          }}
        >
          <label className="flex min-w-0 flex-1 flex-col gap-1.5 text-sm">
            <span className="font-medium">Folder</span>
            <Input
              aria-label="Workspace folder"
              className="font-mono text-sm"
              onChange={(event) => setPath(event.target.value)}
              placeholder="~/Desktop"
              value={path ?? w?.root ?? ""}
            />
          </label>
          <Button disabled={busy || path === null || path === w?.root} type="submit">
            {busy ? "Saving…" : "Save"}
          </Button>
        </form>

        <div className="flex flex-wrap gap-2">
          <Button
            disabled={busy || !w}
            onClick={() => w && void save(w.default)}
            size="sm"
            variant="outline"
          >
            <LaptopIcon /> Use Desktop
          </Button>
          <Button
            disabled={busy || !w}
            onClick={() => w && void save(w.home)}
            size="sm"
            variant="outline"
          >
            <HomeIcon /> Use home folder
          </Button>
          <Button
            disabled={busy || !w}
            onClick={() => setPath(w?.default ?? "")}
            size="sm"
            variant="ghost"
          >
            <FolderOpenIcon /> Fill the path only
          </Button>
        </div>
        <p className="max-w-2xl text-muted-foreground text-xs">
          The workspace is saved in the database, so it survives a restart and applies to the next tool call. The
          default is your Desktop. Use the home folder only if you want EDITH to see every project below it.
        </p>
      </section>

      <section className="flex flex-col gap-2 rounded-xl border bg-card p-4">
        <h3 className="font-medium text-sm">What this changes</h3>
        <ul className="flex list-disc flex-col gap-1 ps-5 text-muted-foreground text-sm">
          <li>All code reads, searches, patches, writes, diffs and undo snapshots are rooted here.</li>
          <li>The Files viewer refuses to open a path outside this folder.</li>
          <li>The optional <code className="text-xs">code_check</code> command runs here after an edit.</li>
          <li>Secrets folders (<code className="text-xs">.ssh</code>, <code className="text-xs">.gnupg</code>, <code className="text-xs">.aws</code>) and <code className="text-xs">.env</code> files stay blocked.</li>
        </ul>
      </section>
    </div>
  );
}
