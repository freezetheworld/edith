"use client";

// Start a mission from the /claude page. It starts empty: the owner then adds the Claude node from the Nodes panel.

import { useState } from "react";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogFooter, DialogHeader, DialogPanel, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { createMission, type Mission } from "@/lib/orchestra";

export function NewMissionDialog({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: (mission: Mission) => void }) {
  return (
    <Dialog onOpenChange={(next) => !next && onClose()} open={open}>
      {open && <Form onClose={onClose} onCreated={onCreated} />}
    </Dialog>
  );
}

function Form({ onClose, onCreated }: { onClose: () => void; onCreated: (mission: Mission) => void }) {
  const [title, setTitle] = useState("");
  const [repo, setRepo] = useState("");
  const [prefix, setPrefix] = useState("");
  const [saving, setSaving] = useState(false);
  const ready = title.trim() && repo.trim().startsWith("/") && !saving;

  const save = async () => {
    if (!ready) return;
    setSaving(true);
    try {
      onCreated(await createMission({ title: title.trim(), repo: repo.trim(), key_prefix: prefix.trim().toUpperCase() || undefined }));
    } catch (error) {
      fail(error, "Could not create the mission");
    } finally {
      setSaving(false);
    }
  };

  return (
    <DialogPopup>
      <DialogHeader>
        <DialogTitle>New mission</DialogTitle>
      </DialogHeader>
      <DialogPanel className="flex flex-col gap-4">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Title</span>
          <Input autoFocus onChange={(event) => setTitle(event.target.value)} placeholder="e.g. Add CSV export to reports" value={title} />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Repository</span>
          <Input className="font-mono" onChange={(event) => setRepo(event.target.value)} placeholder="/home/you/code/project" value={repo} />
          <span className="text-muted-foreground text-xs">The absolute path of a git repo. Agents work in their own worktrees outside it.</span>
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Ticket prefix</span>
          <Input className="font-mono uppercase" maxLength={8} onChange={(event) => setPrefix(event.target.value)} placeholder="From the repo name" value={prefix} />
        </label>
      </DialogPanel>
      <DialogFooter>
        <Button onClick={onClose} variant="outline">Cancel</Button>
        <Button disabled={!ready} onClick={() => void save()}>Create mission</Button>
      </DialogFooter>
    </DialogPopup>
  );
}
