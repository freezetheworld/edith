"use client";

// Who opened, closed and moved which panel lives on the server, shared with the agent; your choice always wins. A panel nobody
// has decided about opens by itself when it has something to show. A panel whose plugin is unloaded is simply not in the list.

import { useEffect, useState } from "react";
import { useAgentActions, usePanelsState } from "@/components/agent-events";
import type { PanelId } from "@/lib/panels";

export function usePanels(active: number | "new") {
  const { watchPanels, setPanel, arrangePanels } = useAgentActions();
  const panelsView = usePanelsState(active === "new" ? null : active);
  const [draft, setDraft] = useState<Partial<Record<PanelId, boolean>>>({}); // a new chat has no record on the server yet
  useEffect(() => {
    if (active !== "new") watchPanels(active);
  }, [active, watchPanels]);
  const view = active === "new" ? undefined : panelsView;
  const all = view?.panels ?? [];
  const entry = (id: PanelId) => all.find((p) => p.id === id);
  const has = (id: PanelId) => !view || !!entry(id);
  return {
    all,
    has,
    wants: (id: PanelId, auto: boolean) => (active === "new" ? (draft[id] ?? false) : has(id) && (entry(id)?.open ?? auto)),
    wish: (id: PanelId, open: boolean) => ({ id, open, at: entry(id)?.at ?? 0, person: entry(id)?.open_by === "person" }),
    /** The position in the shared row: the chat is one of the panels, and can sit anywhere the arrangement puts it. */
    orderOf: (id: PanelId) => Math.max(0, all.findIndex((p) => p.id === id)),
    toggle: (id: PanelId, open: boolean) => {
      if (active === "new") setDraft((d) => ({ ...d, [id]: open }));
      else void setPanel(active, id, open ? "open" : "close").catch(() => undefined);
    },
    move: (id: PanelId, position: number) => {
      if (active !== "new") void setPanel(active, id, "move", position).catch(() => undefined);
    },
    /** The saved grid (columns, each a stack top to bottom), or null when the panels are one row that stacks by itself. */
    grid: view?.grid ?? null,
    gridBy: view?.grid_by ?? null,
    /** Whether the person holds the arrangement (then the agent cannot change it). */
    arrangedByPerson: view?.grid_by === "person" || all.some((p) => p.order_by === "person"),
    arrange: (grid: string[][] | null) => {
      if (active !== "new") void arrangePanels(active, grid).catch(() => undefined);
    },
  };
}
