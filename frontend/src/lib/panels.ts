// Shared panels: the server's record of who opened, closed or moved what (see backend/app/features/panels).
// Which panels exist comes from the server (each feature's FEATURE.toml, plus panels the agent published), so an id is any string.

export type PanelId = string;

export type PanelView = {
  id: PanelId;
  title: string;
  summary: string;
  order?: number;
  icon?: string;
  kind?: string; // react:<component> | markdown | table | iframe | artifact; "" for the chat
  wide?: boolean;
  auto_open_on?: string[]; // tools whose use in this chat opens the panel by itself
  source?: string; // the plugin that provides it
  open: boolean | null; // null: nobody has decided, so it opens by itself when it has something to show
  open_by: "person" | "agent" | null;
  order_by: "person" | "agent" | null;
  reason: string;
  at: number;
};

/** `grid`: columns left to right, each a stack of panel ids top to bottom; null is one row in the panels' order. */
export type PanelsState = { panels: PanelView[]; grid?: string[][] | null; grid_by?: "person" | "agent" | null };
