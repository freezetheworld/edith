// The panels as a grid: columns left to right, each a stack of panels top to bottom. Pure, so it can be tested without a
// browser. The chat is a column of its own; the browser is not in the grid (it sits on the right, see fit.ts).
//
// Without a saved grid each panel is its own column, and when the room is short they stack in pairs instead of being
// hidden. A saved grid (the person's or the agent's) is kept as it is while it fits, and stacked further when it does not.

import { MIN_PANEL, REM } from "./fit.ts";

export type Columns = string[][];
export type Zone = "left" | "right" | "top" | "bottom";

export const PER_COLUMN = 3; // the most a column holds (the server keeps to the same)
export const COMFY_COLUMN = 20 * REM; // below this a lone panel is cramped and stacking reads better
const AUTO_STACK = 2; // the dashboard stacks at most two on its own; three only when someone asked for it

/** The columns for the panels that are shown, in `order`: the saved grid where it has them, a column each for the rest. */
export function columnsFor(order: string[], shown: Set<string>, grid: Columns | null | undefined): Columns {
  const out: Columns = [];
  const placed = new Set<string>();
  for (const column of grid ?? []) {
    const stack = column.filter((id) => shown.has(id) && !placed.has(id));
    for (const id of stack) placed.add(id);
    if (stack.length) out.push(stack);
  }
  for (const id of order) if (shown.has(id) && !placed.has(id)) out.push([id]); // new since the grid was made
  return out;
}

/** How many columns `n` panels get beside the chat in `avail` px: side by side while each is comfortable, stacked in
 * pairs when they are not, and never narrower than MIN_PANEL. 0 when nothing fits. */
export function columnCount(n: number, avail: number): number {
  if (n <= 0) return 0;
  const comfy = Math.floor(avail / COMFY_COLUMN);
  if (comfy >= n) return n;
  if (comfy >= Math.ceil(n / AUTO_STACK)) return Math.max(1, comfy);
  return Math.min(n, Math.max(0, Math.floor(avail / MIN_PANEL)));
}

/** Fit `columns` (chat included) into `max` panel columns beside the chat by stacking neighbours: the two side-by-side
 * columns with the fewest panels between them merge first (the rightmost pair on a tie), so panels stay on their side of
 * the chat; only when no neighbours can merge does one cross the chat. What still does not fit is left out (the caller
 * already chose who goes first). */
export function fitColumns(columns: Columns, max: number, perColumn = AUTO_STACK): Columns {
  const out = columns.map((c) => [...c]);
  const isPanels = (c: string[] | undefined) => !!c && !c.includes("chat");
  while (out.filter(isPanels).length > Math.max(0, max)) {
    const panelAt = out.map((c, i) => (isPanels(c) ? i : -1)).filter((i) => i >= 0);
    const pairs = panelAt.slice(0, -1).map((a, k) => [a, panelAt[k + 1]!] as const);
    const fits = pairs.filter(([a, b]) => out[a]!.length + out[b]!.length <= perColumn);
    const near = fits.filter(([a, b]) => b === a + 1);
    const pool = near.length ? near : fits;
    const best = pool.reduce<(typeof pool)[number] | null>((m, pr) => (!m || out[pr[0]]!.length + out[pr[1]]!.length <= out[m[0]]!.length + out[m[1]]!.length ? pr : m), null);
    if (best) {
      out[best[0]]!.push(...out[best[1]]!);
      out.splice(best[1], 1);
    } else if (perColumn < PER_COLUMN) return fitColumns(out, max, PER_COLUMN); // pairs did not do it: allow three
    else out.splice(panelAt[panelAt.length - 1]!, 1); // no room even then
  }
  return out;
}

/** Where `id` lands when dropped on `target`'s `zone`: beside it as a new column (left, right) or into its stack (top,
 * bottom). Nothing joins the chat's column; a drop on the chat's top or bottom counts as beside it. */
export function dropPanel(columns: Columns, id: string, target: string, zone: Zone): Columns {
  if (id === target) return columns;
  const out = columns.map((c) => c.filter((p) => p !== id)).filter((c) => c.length);
  const col = out.findIndex((c) => c.includes(target));
  if (col < 0) return columns;
  const stack = out[col]!;
  if (id === "chat" || target === "chat" || zone === "left" || zone === "right") {
    const side = zone === "right" || (zone === "bottom" && target === "chat") ? 1 : 0;
    out.splice(col + side, 0, [id]);
    return out;
  }
  stack.splice(stack.indexOf(target) + (zone === "bottom" ? 1 : 0), 0, id);
  return stack.length > PER_COLUMN ? columns : out;
}

/** Keyboard moves: up and down within the stack; left and right to the neighbouring column (as a column of its own when
 * it was alone, else out of its stack beside it). */
export function nudge(columns: Columns, id: string, dir: "up" | "down" | "left" | "right"): Columns {
  const col = columns.findIndex((c) => c.includes(id));
  if (col < 0) return columns;
  const stack = columns[col]!;
  const at = stack.indexOf(id);
  if (dir === "up" || dir === "down") {
    const to = at + (dir === "up" ? -1 : 1);
    if (to < 0 || to >= stack.length) return columns;
    const next = columns.map((c) => [...c]);
    [next[col]![at], next[col]![to]] = [stack[to]!, id];
    return next;
  }
  if (stack.length > 1) return dropPanel(columns, id, stack[0]!, dir);
  const neighbour = columns[col + (dir === "left" ? -1 : 1)];
  return neighbour ? dropPanel(columns, id, neighbour[0]!, dir) : columns;
}

/** Each panel's place: its grid column, and where it sits in that column's height (percent from the top, and percent tall).
 * A stack splits its height by the panels' weights (1 each unless resized), so a column of two and one of three both fill it. */
export function cells(columns: Columns, weights: Record<string, number> = {}): Record<string, { col: number; top: number; height: number; index: number; of: number }> {
  const out: Record<string, { col: number; top: number; height: number; index: number; of: number }> = {};
  columns.forEach((stack, col) => {
    const w = stack.map((id) => Math.max(0.05, weights[id] ?? 1));
    const total = w.reduce((a, b) => a + b, 0);
    let top = 0;
    stack.forEach((id, index) => {
      const height = (w[index]! / total) * 100;
      out[id] = { col: col + 1, top, height, index, of: stack.length };
      top += height;
    });
  });
  return out;
}

/** The weights after the split between stacked panels `above` and `below` moved by `dy` px in a column `columnPx` tall.
 * Each keeps at least `minPx`; the pair's total, and so every other panel in the column, stays as it was. */
export function resplit(weights: Record<string, number>, stack: string[], above: string, below: string, dy: number, columnPx: number, minPx = 120): Record<string, number> {
  const w = Object.fromEntries(stack.map((id) => [id, Math.max(0.05, weights[id] ?? 1)]));
  const total = Object.values(w).reduce((a, b) => a + b, 0);
  const pair = w[above]! + w[below]!;
  const pairPx = (pair / total) * columnPx;
  const abovePx = Math.min(Math.max((w[above]! / total) * columnPx + dy, minPx), pairPx - minPx);
  if (pairPx < 2 * minPx) return weights;
  return { ...weights, [above]: (abovePx / pairPx) * pair, [below]: ((pairPx - abovePx) / pairPx) * pair };
}

export const sameColumns = (a: Columns, b: Columns) => JSON.stringify(a) === JSON.stringify(b);
