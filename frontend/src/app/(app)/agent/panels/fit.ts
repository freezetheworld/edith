// How much room the chat, its side panels and the browser column each get. Pure, so it can be tested without a browser.
//
// Rule: the chat never gets narrower than MIN_CHAT. A docked browser prefers 44% of the room but shrinks (down to MIN_STAGE)
// to make room for panels you opened, counted as columns of two since panels stack when the room is short (grid.ts). When they still do not all fit, the panels opened longest ago give way first (they stay
// "open" in the header buttons and come back when there is room), and if even the browser cannot sit beside the chat, it
// drops below it.

export const REM = 16;
export const MIN_CHAT = 28 * REM;
export const EXPANDED_CHAT = 24 * REM; // the chat while the browser is expanded: deliberately narrow
export const MIN_STAGE = 22 * REM;
export const MIN_PANEL = 16 * REM;
export const GAP = 8;
export const MAX_PANELS = 4;

export type StageMode = "closed" | "docked" | "expanded";

export type Layout = {
  /** The browser sits below the chat instead of beside it, because beside would squeeze the chat. */
  stacked: boolean;
  /** Width of the docked browser column in px; null when it is closed, expanded (fills the rest) or stacked. */
  stagePx: number | null;
  /** The chat's minimum width in px (0 when the page is not in its side-by-side layout). */
  chatMinPx: number;
  /** How many side panel columns fit beside the chat. */
  maxPanels: number;
  /** The px left beside the chat for panel columns (Infinity when the page is not side by side). */
  avail: number;
  /** The width in rem each of `count` shown panels gets, never above `wide`. */
  panelRem: (count: number, wide: number) => number;
};

const clamp = (n: number, lo: number, hi: number) => Math.min(Math.max(n, lo), hi);

/** `room` is the width of the area holding the chat card and the browser column, in px; `row` is whether the page is in its side-by-side layout (lg and up); `wanted` is how many panels are open. */
export function planLayout(room: number, row: boolean, mode: StageMode, wanted = MAX_PANELS): Layout {
  if (!row || room <= 0) {
    return { stacked: false, stagePx: null, chatMinPx: 0, maxPanels: MAX_PANELS, avail: Number.POSITIVE_INFINITY, panelRem: (count, wide) => (count >= 3 ? 16 : count === 2 ? 19 : wide) };
  }
  const chatMin = mode === "expanded" ? EXPANDED_CHAT : MIN_CHAT;
  let stacked = false;
  let stagePx: number | null = null;
  let avail = room - chatMin; // what is left for panels beside the chat
  if (mode !== "closed") {
    const free = room - GAP - chatMin;
    if (free < MIN_STAGE) stacked = true;
    else if (mode === "docked") {
      stagePx = clamp(Math.min(Math.round(room * 0.44), free - Math.ceil(wanted / 2) * MIN_PANEL), MIN_STAGE, free);
      avail = free - stagePx;
    } else avail = free - MIN_STAGE; // expanded: the browser takes whatever the card leaves, at least MIN_STAGE
  }
  const maxPanels = clamp(Math.floor(avail / MIN_PANEL), 0, MAX_PANELS);
  const panelRem = (count: number, wide: number) => (count <= 0 ? wide : clamp(Math.floor(avail / count / REM), 16, wide));
  return { stacked, stagePx, chatMinPx: chatMin, maxPanels, avail, panelRem };
}

export type PanelWish = { id: string; open: boolean; at: number; person?: boolean };

/** The panels that are shown: `always` (the chat) is never dropped; of the rest that are wanted open, the ones the person
 * opened first (an agent's panel never pushes theirs out), then the most recently opened, as many as fit. Ties keep list order. */
export function shownPanels(panels: PanelWish[], max: number, always: Set<string> = new Set()): Set<string> {
  const fixed = panels.filter((p) => always.has(p.id));
  const open = panels.map((p, i) => ({ ...p, i })).filter((p) => p.open && !always.has(p.id));
  open.sort((a, b) => Number(!!b.person) - Number(!!a.person) || b.at - a.at || a.i - b.i);
  return new Set([...fixed.map((p) => p.id), ...open.slice(0, Math.max(0, max)).map((p) => p.id)]);
}
