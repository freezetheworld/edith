"use client";

// The Nodes panel: the nodes a mission can hold, as plugins declare them in FEATURE.toml (GET /orchestra/nodes), with Add for the ones not in the
// open mission yet and Select for the ones that are. Adding saves the mission's node list (PATCH /missions/{id}); the
// canvas then draws the node, and selecting it opens its panel.

import { PlusIcon } from "lucide-react";
import { useState } from "react";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { type NodeKindDto, setMissionNodes } from "@/lib/orchestra";
import { cn } from "@/lib/utils";
import { panelIcon } from "../../agent/panels/registry";
import { NODE_REGISTRY } from "../nodes/registry";

type Props = {
  missionId: number | null;
  nodes: string[];
  selected: string | null;
  onAdded: (kind: string) => void;
  onSelect: (nodeId: string) => void;
};

export function NodesPanel({ missionId, nodes, selected, onAdded, onSelect }: Props) {
  const registry = useApi<NodeKindDto[]>("/orchestra/nodes");
  const [busy, setBusy] = useState<string | null>(null);

  const add = async (kind: string) => {
    if (missionId === null) return;
    setBusy(kind);
    try {
      await setMissionNodes(missionId, [...nodes, kind]);
      onAdded(kind);
    } catch (error) {
      fail(error, "Could not add the node");
    } finally {
      setBusy(null);
    }
  };

  if (registry.error) return <p className="px-3 py-2 text-[11px] text-destructive-foreground">{registry.error}</p>;
  if (!registry.data) return <p className="px-3 py-2 text-[11px] text-muted-foreground">Loading nodes…</p>;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto p-2">
      {missionId === null && <p className="px-1 pb-1 text-[11px] text-muted-foreground">Create a mission with + to add nodes to it.</p>}
      {registry.data.map((node) => {
        const entry = NODE_REGISTRY[node.kind];
        const added = nodes.includes(node.kind);
        const active = Boolean(entry && selected === entry.nodeId);
        return (
          <div className={cn("flex items-start gap-2 rounded-lg border p-2.5", active && "border-brand/50")} key={node.kind}>
            <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-brand-soft text-brand">
              {entry ? entry.icon("size-4") : panelIcon(node.icon)}
            </span>
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <span className="font-medium text-xs">{node.label}</span>
              <span className="text-[10px] text-muted-foreground leading-snug">{node.description}</span>
            </span>
            {added ? (
              <Button disabled={!entry} onClick={() => entry && onSelect(entry.nodeId)} size="xs" variant={active ? "default" : "outline"}>
                {active ? "Selected" : "Select"}
              </Button>
            ) : (
              <Button
                disabled={missionId === null || !entry || busy !== null}
                onClick={() => void add(node.kind)}
                size="xs"
                title={entry ? undefined : "This page does not know how to draw this node yet."}
                variant="outline"
              >
                <PlusIcon className="size-3" /> Add
              </Button>
            )}
          </div>
        );
      })}
    </div>
  );
}
