"use client";

// The Layout button above the chat: let the panels fit the room by themselves (and EDITH arrange them), put every panel in
// one row, or stack them in pairs. Dragging a panel onto another one makes a grid of your own.

import { LayoutDashboardIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Menu, MenuGroup, MenuGroupLabel, MenuPopup, MenuRadioGroup, MenuRadioItem, MenuTrigger } from "@/components/ui/menu";
import type { Columns } from "./grid";

type Props = {
  /** The panel columns being shown now, the chat's included. */
  columns: Columns;
  /** Saved grid and who made it; null grid is the automatic layout. */
  grid: Columns | null;
  arrangedByPerson: boolean;
  onArrange: (grid: Columns | null) => void;
};

const row = (columns: Columns) => columns.flat().map((id) => [id]);
function pairs(columns: Columns): Columns {
  const out: Columns = [];
  for (const id of columns.flat()) {
    const last = out[out.length - 1];
    if (id === "chat") out.push([id]);
    else if (last && last.length === 1 && last[0] !== "chat") last.push(id);
    else out.push([id]);
  }
  return out;
}

export function LayoutMenu({ columns, grid, arrangedByPerson, onArrange }: Props) {
  const current = grid ? (columns.every((c) => c.length === 1) ? "row" : "grid") : arrangedByPerson ? "row" : "auto";
  return (
    <Menu>
      <MenuTrigger render={<Button aria-label="Panel layout" size="icon-sm" title="Panel layout" variant="ghost" />}>
        <LayoutDashboardIcon />
      </MenuTrigger>
      <MenuPopup align="end" className="w-72">
        <MenuGroup>
        <MenuGroupLabel>Panel layout</MenuGroupLabel>
        <MenuRadioGroup
          onValueChange={(v) => onArrange(v === "auto" ? null : v === "row" ? row(columns) : pairs(columns))}
          value={current}
        >
          <MenuRadioItem closeOnClick value="auto">
            <span className="flex flex-col">
              Auto
              <span className="text-muted-foreground text-xs">Fits the room, stacking panels when it is short. EDITH may arrange them.</span>
            </span>
          </MenuRadioItem>
          <MenuRadioItem closeOnClick value="row">
            <span className="flex flex-col">
              One row
              <span className="text-muted-foreground text-xs">Each panel its own column.</span>
            </span>
          </MenuRadioItem>
          <MenuRadioItem closeOnClick value="grid">
            <span className="flex flex-col">
              Grid
              <span className="text-muted-foreground text-xs">Panels stacked in pairs. Drag a header onto another panel to make your own.</span>
            </span>
          </MenuRadioItem>
        </MenuRadioGroup>
        </MenuGroup>
      </MenuPopup>
    </Menu>
  );
}
