"use client";

// The Design node (backend/app/features/design): an animated folder right of Claude holding the owner's reference
// images. Drop images on it (it opens while a file hovers), click it to open its sheet, and connect it to Claude by
// dragging its port onto the Claude node or clicking the port. Only the lead sees the images; the crew never does.
// The node only reads props: the canvas owns pan/zoom and the clock, the page owns the uploads.

import { PlugIcon, UnplugIcon } from "lucide-react";
import { useRef, useState } from "react";
import { Folder as FolderComponent } from "@/components/ui/folder-component";
import { imageFiles } from "@/lib/design";
import { cn } from "@/lib/utils";
import type { LayoutNode } from "./fan.ts";

export const DESIGN_W = 232;
export const DESIGN_H = 236;
const GAP = 112; // from Claude's right edge: room for the edge and its port

export type DesignNodeData = {
  /** Thumbnail URLs, newest first; the folder shows three. */
  images: readonly string[];
  count: number;
  connected: boolean;
  /** Images Claude has not looked at yet. */
  unseen: number;
  uploading: boolean;
};

export type DesignBox = { x: number; y: number; w: number; h: number };

/** Right of Claude, on Claude's row: the crew fan starts a row lower, so the two never meet. */
export function placeDesign(lead: LayoutNode): DesignBox {
  return { x: lead.x + lead.w + GAP, y: lead.y + (lead.h - DESIGN_H) / 2, w: DESIGN_W, h: DESIGN_H };
}

type Props = {
  data: DesignNodeData;
  box: DesignBox;
  lead: LayoutNode;
  selected: boolean;
  motion: boolean;
  onSelect: () => void;
  onFiles: (files: File[]) => void;
  onConnect: (connected: boolean) => void;
};

export function DesignNode({ data, box, lead, selected, motion, onSelect, onFiles, onConnect }: Props) {
  const [dragOver, setDragOver] = useState(false);
  const [hover, setHover] = useState(false);
  // While the port is dragged: the pointer in board coordinates, for the loose wire.
  const [wire, setWire] = useState<{ x: number; y: number } | null>(null);
  const nodeRef = useRef<HTMLDivElement>(null);
  const dragStart = useRef<{ x: number; y: number } | null>(null);

  const from = { x: lead.x + lead.w, y: lead.y + lead.h / 2 }; // Claude's right side
  const port = { x: box.x, y: box.y + box.h / 2 - 14 }; // the folder's left side, level with its middle
  const left = Math.min(from.x, wire?.x ?? from.x) - 8;
  const top = Math.min(from.y, port.y, wire?.y ?? port.y) - 40;
  const right = Math.max(port.x, wire?.x ?? port.x) + 8;
  const bottom = Math.max(from.y, port.y, wire?.y ?? port.y) + 40;
  const end = wire ?? from;
  const midX = (port.x + end.x) / 2;
  const path = `M ${port.x - left} ${port.y - top} C ${midX - left} ${port.y - top}, ${midX - left} ${end.y - top}, ${end.x - left} ${end.y - top}`;

  /** Screen point → board point, from the node's own rect (the canvas scales the whole board uniformly). */
  const toBoard = (clientX: number, clientY: number) => {
    const rect = nodeRef.current?.getBoundingClientRect();
    if (!rect || !rect.width) return null;
    const k = rect.width / box.w;
    return { x: box.x + (clientX - rect.left) / k, y: box.y + (clientY - rect.top) / k };
  };

  const onPortDown = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.stopPropagation();
    dragStart.current = { x: event.clientX, y: event.clientY };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPortMove = (event: React.PointerEvent<HTMLButtonElement>) => {
    const start = dragStart.current;
    if (!start) return;
    if (!wire && Math.abs(event.clientX - start.x) + Math.abs(event.clientY - start.y) < 4) return;
    setWire(toBoard(event.clientX, event.clientY));
  };
  const onPortUp = (event: React.PointerEvent<HTMLButtonElement>) => {
    const start = dragStart.current;
    dragStart.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    if (!start) return;
    if (!wire) {
      onConnect(!data.connected); // a click on the port toggles
      return;
    }
    setWire(null);
    const target = document.elementFromPoint(event.clientX, event.clientY);
    if (target instanceof Element && target.closest('[data-node="claude"]')) onConnect(true);
  };

  const status = data.uploading
    ? "Uploading…"
    : data.count === 0
      ? "Drop, paste or upload images"
      : `${data.count} image${data.count === 1 ? "" : "s"}${data.connected && data.unseen > 0 ? ` · ${data.unseen} new for Claude` : ""}`;

  return (
    <>
      <svg
        aria-hidden="true"
        className="pointer-events-none absolute overflow-visible"
        height={bottom - top}
        style={{ left, top, zIndex: 1 }}
        width={right - left}
      >
        <path
          className={cn(data.connected && !wire && motion && "edge-flow")}
          d={path}
          fill="none"
          stroke={data.connected || wire ? "var(--brand)" : "var(--node-edge-hover, currentColor)"}
          strokeDasharray={data.connected && !wire ? (motion ? "6 22" : undefined) : "4 6"}
          strokeLinecap="round"
          strokeOpacity={data.connected || wire ? 0.9 : 0.6}
          strokeWidth={data.connected ? 2 : 1.5}
        />
        {data.connected && !wire && motion && <path d={path} fill="none" stroke="var(--brand)" strokeOpacity={0.25} strokeWidth={2} />}
      </svg>

      <div
        aria-label={`Design references: ${status}. ${data.connected ? "Connected to Claude." : "Not connected to Claude."}`}
        className={cn(
          "orchestra-spawn absolute flex flex-col items-center rounded-[22px] border bg-card/60 outline-none backdrop-blur-sm transition-[border-color,box-shadow]",
          selected ? "border-brand shadow-[0_0_0_3px_color-mix(in_oklab,var(--brand)_25%,transparent)]" : "border-transparent",
          dragOver && "border-brand border-dashed",
        )}
        data-node="design"
        onClick={onSelect}
        onDragEnter={(event) => {
          if (Array.from(event.dataTransfer.types).includes("Files")) {
            event.preventDefault();
            setDragOver(true);
          }
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragOver(false);
        }}
        onDragOver={(event) => {
          if (Array.from(event.dataTransfer.types).includes("Files")) {
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
          }
        }}
        onDrop={(event) => {
          event.preventDefault();
          setDragOver(false);
          const files = imageFiles(event.dataTransfer);
          if (files.length > 0) onFiles(files);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onSelect();
          }
        }}
        onPointerEnter={() => setHover(true)}
        onPointerLeave={() => setHover(false)}
        ref={nodeRef}
        role="button"
        style={{ left: box.x, top: box.y, width: box.w, height: box.h, zIndex: selected ? 3 : 2 }}
        tabIndex={0}
      >
        <div className="pointer-events-none mt-3 h-[176px] w-[209px]">
          <FolderComponent color="auto" hovered={hover || dragOver} images={data.images.slice(0, 3)} interactive={false} open={dragOver || (selected && data.count > 0)} size="sm" />
        </div>
        <span className="mt-auto mb-3 flex max-w-[90%] flex-col items-center leading-tight">
          <span className="font-medium text-xs">Design</span>
          <span className={cn("truncate text-[10px] text-muted-foreground", data.uploading && motion && "animate-pulse")}>{status}</span>
        </span>

        <button
          aria-label={data.connected ? "Disconnect from Claude" : "Connect to Claude (or drag onto Claude)"}
          className={cn(
            "absolute -start-3 flex size-6 cursor-crosshair items-center justify-center rounded-full border bg-card shadow-sm outline-none focus-visible:ring-2 focus-visible:ring-ring",
            data.connected ? "border-brand text-brand" : "text-muted-foreground hover:text-foreground",
          )}
          onClick={(event) => event.stopPropagation()}
          onPointerCancel={() => {
            dragStart.current = null;
            setWire(null);
          }}
          onPointerDown={onPortDown}
          onPointerMove={onPortMove}
          onPointerUp={onPortUp}
          style={{ top: box.h / 2 - 14 - 12 }}
          title={data.connected ? "Connected to Claude: click to disconnect" : "Drag onto Claude, or click, to connect"}
          type="button"
        >
          {data.connected ? <PlugIcon className="size-3" /> : <UnplugIcon className="size-3" />}
        </button>
      </div>
    </>
  );
}
