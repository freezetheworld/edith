"use client";

import { useState } from "react";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogFooter, DialogHeader, DialogPanel, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { Project } from "@/lib/agent";

/** Create or edit a project. The instructions are given to the agent in every chat inside it. */
export function ProjectDialog({ target, onClose, onSaved }: { target: Project | "new" | null; onClose: () => void; onSaved: (project: Project) => void }) {
  return (
    <Dialog onOpenChange={(open) => !open && onClose()} open={target !== null}>
      {target !== null && <Form key={target === "new" ? "new" : target.id} onClose={onClose} onSaved={onSaved} target={target} />}
    </Dialog>
  );
}

function Form({ target, onClose, onSaved }: { target: Project | "new"; onClose: () => void; onSaved: (project: Project) => void }) {
  const editing = target === "new" ? null : target;
  const [name, setName] = useState(editing?.name ?? "");
  const [instructions, setInstructions] = useState(editing?.instructions ?? "");
  const [saving, setSaving] = useState(false);
  const save = async () => {
    setSaving(true);
    try {
      const body = { name, instructions };
      const project = editing ? await api<Project>(`/projects/${editing.id}`, { method: "PATCH", body }) : await api<Project>("/projects", { method: "POST", body });
      onSaved(project);
    } catch (error) {
      fail(error, "Could not save the project");
    } finally {
      setSaving(false);
    }
  };
  return (
    <DialogPopup>
      <DialogHeader>
        <DialogTitle>{editing ? "Edit project" : "New project"}</DialogTitle>
      </DialogHeader>
      <DialogPanel className="flex flex-col gap-4">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Name</span>
          <Input autoFocus onChange={(e) => setName(e.target.value)} placeholder="e.g. Job hunt" value={name} />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Instructions</span>
          <Textarea onChange={(e) => setInstructions(e.target.value)} placeholder="What this project is for, and anything the agent should always keep in mind here. Optional." rows={5} value={instructions} />
          <span className="text-muted-foreground text-xs">Every chat in this project starts with these.</span>
        </label>
      </DialogPanel>
      <DialogFooter>
        <Button onClick={onClose} variant="outline">Cancel</Button>
        <Button disabled={!name.trim() || saving} onClick={() => void save()}>{editing ? "Save project" : "Create project"}</Button>
      </DialogFooter>
    </DialogPopup>
  );
}
