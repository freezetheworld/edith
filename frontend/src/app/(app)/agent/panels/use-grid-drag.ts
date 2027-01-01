"use client";

// Drag a panel by its header onto another panel: drop on its left or right edge to sit beside it as a column of its own,
// on its top or bottom half to stack with it. A marker shows where it will land; Escape cancels. Arrow keys on a focused
// header move it too (up and down within the stack, left and right between columns).
//
// The marker is one element moved by hand, so a drag re-renders nothing but the lifted header.

import { useEffect, useRef, useState } from "react";
import { type Columns, dropPanel, nudge, sameColumns, type Zone } from "./grid";

export type Nudge = "up" | "down" | "left" | "right";
export type GridHandle = { lifted?: boolean; onGrab?: (e: React.PointerEvent) => void; onStep?: (step: -1 | 1) => void; onNudge?: (dir: Nudge) => void };

const cellOf = (id: string) => document.querySelector<HTMLElement>(`[data-panel-cell="${id}"]`);

/** Which edge of `box` the point is nearest to. The chat only takes drops beside it. */
export function zoneAt(box: { left: number; top: number; width: number; height: number }, x: number, y: number, besideOnly: boolean): Zone {
  const fx = (x - box.left) / box.width;
  const fy = (y - box.top) / box.height;
  if (besideOnly) return fx < 0.5 ? "left" : "right";
  // the outer quarter of each side is "beside"; the rest is the top or bottom half of the stack
  if (fx < 0.25) return "left";
  if (fx > 0.75) return "right";
  return fy < 0.5 ? "top" : "bottom";
}

function marker(): HTMLDivElement {
  const el = document.createElement("div");
  Object.assign(el.style, { position: "fixed", zIndex: "60", pointerEvents: "none", borderRadius: "8px", transition: "all 120ms cubic-bezier(0.16,1,0.3,1)", display: "none" });
  el.className = "bg-brand/15 ring-2 ring-brand/60";
  document.body.appendChild(el);
  return el;
}

function place(el: HTMLDivElement, box: DOMRect, zone: Zone) {
  const half = { left: [0, 0, 0.5, 1], right: [0.5, 0, 0.5, 1], top: [0, 0, 1, 0.5], bottom: [0, 0.5, 1, 0.5] }[zone];
  Object.assign(el.style, {
    display: "block",
    left: `${box.left + box.width * half[0]! + 4}px`,
    top: `${box.top + box.height * half[1]! + 4}px`,
    width: `${box.width * half[2]! - 8}px`,
    height: `${box.height * half[3]! - 8}px`,
  });
}

export function useGridDrag(columns: Columns, arrange: (next: Columns) => void) {
  const [lifted, setLifted] = useState<string | null>(null);
  const cancel = useRef<(() => void) | null>(null);
  useEffect(() => () => cancel.current?.(), []); // a drag going when the view goes away leaves nothing behind
  const ids = columns.flat();
  const commit = (next: Columns) => {
    if (!sameColumns(next, columns)) arrange(next);
  };

  const begin = (id: string, e: React.PointerEvent) => {
    if (e.button !== 0 || ids.length < 2 || (e.target as HTMLElement).closest("button")) return;
    cancel.current?.();
    const start = { x: e.clientX, y: e.clientY };
    const body = document.body.style;
    let started = false;
    let target: { id: string; zone: Zone } | null = null;
    let mark: HTMLDivElement | null = null;
    const own = cellOf(id);
    const stop = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      window.removeEventListener("keydown", onKey);
      mark?.remove();
      if (own) own.style.opacity = "";
      body.userSelect = "";
      body.cursor = "";
      cancel.current = null;
      if (started) setLifted(null);
    };
    const onMove = (m: PointerEvent) => {
      if (!started && Math.hypot(m.clientX - start.x, m.clientY - start.y) < 4) return; // a click on the header is not a drag
      if (!started) {
        started = true;
        body.userSelect = "none";
        body.cursor = "grabbing";
        if (own) own.style.opacity = "0.55";
        mark = marker();
        setLifted(id);
      }
      const over = document.elementsFromPoint(m.clientX, m.clientY).map((el) => el.closest<HTMLElement>("[data-panel-cell]")).find((el) => el && el.dataset.panelCell !== id);
      const tid = over?.dataset.panelCell;
      if (!over || !tid || !ids.includes(tid)) {
        target = null;
        if (mark) mark.style.display = "none";
        return;
      }
      const box = over.getBoundingClientRect();
      const zone = zoneAt(box, m.clientX, m.clientY, tid === "chat" || id === "chat");
      target = { id: tid, zone };
      if (mark) place(mark, box, zone);
    };
    const onUp = () => {
      const drop = started ? target : null;
      stop();
      if (drop) commit(dropPanel(columns, id, drop.id, drop.zone));
    };
    const onCancel = () => stop();
    const onKey = (k: KeyboardEvent) => {
      if (k.key === "Escape") stop();
    };
    cancel.current = onCancel;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    window.addEventListener("keydown", onKey);
  };

  return {
    /** The panel's header: the part you grab. */
    handle: (id: string): GridHandle =>
      ids.length < 2 || !ids.includes(id)
        ? {}
        : {
            lifted: lifted === id,
            onGrab: (e: React.PointerEvent) => begin(id, e),
            onStep: (step: -1 | 1) => commit(nudge(columns, id, step < 0 ? "left" : "right")),
            onNudge: (dir: Nudge) => commit(nudge(columns, id, dir)),
          },
  };
}
