// The frontend half of the mission nodes. A plugin declares a node in its FEATURE.toml (`[[plugins.nodes]]`; Claude
// Code declares `claude`), the backend lists the active ones (GET /orchestra/nodes) and validates a mission's list; this
// file says how each kind is drawn and which sheet opens when its node is selected on the canvas. A kind with no entry
// here is listed in the Nodes panel with its plugin's icon and cannot be added until the page can draw it.

import { FolderOpenIcon } from "lucide-react";
import type { ReactNode } from "react";
import { ClaudeMark } from "@/components/icons/claude-mark";

export type NodeEntry = {
  kind: string;
  /** The canvas id of the node (the lead node is "claude" in viewport/fan.ts). */
  nodeId: string;
  /** The dock panel that opens while this node is selected. */
  panel: "claude" | "design";
  icon: (className: string) => ReactNode;
};

export const NODE_REGISTRY: Record<string, NodeEntry> = {
  claude: { kind: "claude", nodeId: "claude", panel: "claude", icon: (className) => <ClaudeMark className={className} /> },
  // features/design: reference images only Claude sees; the folder right of the lead (viewport/design-node.tsx).
  design: { kind: "design", nodeId: "design", panel: "design", icon: (className) => <FolderOpenIcon className={className} /> },
};

/** The registry entry whose node has this canvas id, if any. */
export const entryForNode = (nodeId: string | null) => Object.values(NODE_REGISTRY).find((entry) => entry.nodeId === nodeId) ?? null;
