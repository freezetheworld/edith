"use client";

// Resize a panel from any side or corner. Its left and right edges set its column's width (the chat gives or takes the
// difference, and never goes below its minimum); its top and bottom edges move the split with the panel above or below.
// Double-click an edge to put that size back. Sizes are this screen's business, so they live in this browser.
//
// While dragging, the sizes are written straight to the grid's style; React hears only the result, on release.

import { useMemo } from "react";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { MIN_PANEL, REM } from "./fit";
import { type Columns, cells, resplit } from "./grid";

export type Edge = "left" | "right" | "top" | "bottom" | "top-left" | "top-right" | "bottom-left" | "bottom-right";
export type Sizes = { w: Record<string, number>; h: Record<string, number> }; // column width in rem by panel; stack weights

const EMPTY: Sizes = { w: {}, h: {} };

function parse(raw: string): Sizes {
  try {
    const v = JSON.parse(raw) as Partial<Sizes>;
    return { w: v.w ?? {}, h: v.h ?? {} };
  } catch {
    return EMPTY;
  }
}

export function usePanelSizes() {
  const [raw, setRaw] = useLocalSetting<string>("panel-sizes", "{}");
  const sizes = useMemo(() => parse(raw), [raw]);
  return { sizes, setSizes: (next: Sizes) => setRaw(JSON.stringify(next)) };
}

const cellOf = (id: string) => document.querySelector<HTMLElement>(`[data-panel-cell="${id}"]`);

type Args = {
  columns: Columns;
  sizes: Sizes;
  setSizes: (next: Sizes) => void;
  grid: React.RefObject<HTMLElement | null>;
  /** The grid's column template with column `col` (0-based) at `rem` instead of its usual width. */
  tracks: (override?: { col: number; rem: number }) => string;
  chatMinPx: number;
};

export function usePanelResize({ columns, sizes, setSizes, grid, tracks, chatMinPx }: Args) {
  const begin = (id: string, edge: Edge, e: React.PointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const col = columns.findIndex((c) => c.includes(id));
    const stack = columns[col];
    const own = cellOf(id);
    const container = grid.current;
    if (!stack || !own || !container) return;
    const start = { x: e.clientX, y: e.clientY };
    const horizontal = edge.includes("left") ? -1 : edge.includes("right") ? 1 : 0;
    const at = stack.indexOf(id);
    const pair = edge.startsWith("top") ? [stack[at - 1], id] : edge.startsWith("bottom") ? [id, stack[at + 1]] : [undefined, undefined];
    const vertical = pair[0] && pair[1] ? (pair as [string, string]) : null;
    const startW = own.getBoundingClientRect().width;
    const chatW = cellOf("chat")?.getBoundingClientRect().width ?? 0;
    const maxW = Math.max(MIN_PANEL, startW + chatW - chatMinPx);
    const columnPx = container.getBoundingClientRect().height;
    let width: number | null = null;
    let weights: Record<string, number> | null = null;
    const body = document.body.style;
    body.userSelect = "none";
    body.cursor = getComputedStyle(e.currentTarget).cursor;
    const onMove = (m: PointerEvent) => {
      if (horizontal) {
        width = Math.min(Math.max(startW + horizontal * (m.clientX - start.x), MIN_PANEL), maxW);
        container.style.gridTemplateColumns = tracks({ col, rem: width / REM });
      }
      if (vertical) {
        weights = resplit(sizes.h, stack, vertical[0], vertical[1], m.clientY - start.y, columnPx);
        const placed = cells([stack], weights);
        for (const p of stack) {
          const el = cellOf(p);
          if (el) Object.assign(el.style, { top: `${placed[p]!.top}%`, height: `${placed[p]!.height}%` });
        }
      }
    };
    const stop = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      body.userSelect = "";
      body.cursor = "";
      if (width === null && weights === null) return;
      const w = width === null ? sizes.w : { ...sizes.w, ...Object.fromEntries(stack.map((p) => [p, Math.round((width! / REM) * 4) / 4])) };
      setSizes({ w, h: weights ?? sizes.h });
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  };

  /** Back to the usual width (left, right) or an even split (top, bottom). */
  const reset = (id: string, edge: Edge) => {
    const stack = columns.find((c) => c.includes(id)) ?? [];
    const w = { ...sizes.w };
    const h = { ...sizes.h };
    if (edge.includes("left") || edge.includes("right")) for (const p of stack) delete w[p];
    if (edge.includes("top") || edge.includes("bottom")) for (const p of stack) delete h[p];
    setSizes({ w, h });
  };

  /** The edges a panel can be resized from: left and right always, top and bottom where it shares the column. */
  const edges = (id: string): Edge[] => {
    const stack = columns.find((c) => c.includes(id)) ?? [];
    const i = stack.indexOf(id);
    const up = i > 0;
    const down = i >= 0 && i < stack.length - 1;
    return [
      "left",
      "right",
      ...(up ? (["top", "top-left", "top-right"] as const) : []),
      ...(down ? (["bottom", "bottom-left", "bottom-right"] as const) : []),
    ];
  };

  return { begin, reset, edges };
}
