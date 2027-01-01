"use client";

// A column on the right of the chat, part of the same surface: no card of its own, just a divider line, running from the top
// edge down. Sources and Tools are each one of these (and each has its own button in the chat header).

import { GripVerticalIcon, XIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type Props = {
  title: string;
  icon: React.ReactNode;
  count?: number;
  hint?: string;
  onClose: () => void;
  children: React.ReactNode;
  className?: string;
  /** The panel's width in rem; the column around it animates to the same size. */
  rem?: number;
  /** Being dragged right now. */
  lifted?: boolean;
  /** Left out when there is nothing to swap with. */
  onGrab?: (e: React.PointerEvent) => void;
  onStep?: (step: -1 | 1) => void;
  /** Arrow keys in the grid: up and down within the stack, left and right between columns. Takes over from onStep. */
  onNudge?: (dir: "up" | "down" | "left" | "right") => void;
  /** The light divider on the left; off for the first column in the row. */
  divided?: boolean;
};

export function SidePanel({ title, icon, count, hint, onClose, children, className, rem, lifted, onGrab, onStep, onNudge, divided = true }: Props) {
  const keys = onNudge ?? (onStep ? (dir: string) => (dir === "left" ? onStep(-1) : dir === "right" ? onStep(1) : undefined) : undefined);
  return (
    <aside aria-label={title} className={cn("group/panel flex h-full min-h-0 flex-col", divided && "border-s border-divider", lifted && "rounded-lg border-transparent bg-card shadow-2xl ring-1 ring-brand/50", className)} style={rem ? { width: `${rem}rem` } : undefined}>
      <header
        aria-label={keys ? `Move ${title.toLowerCase()}: drag onto another panel, or use the arrow keys` : undefined}
        className={cn("flex items-center gap-2 px-3 py-2 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring", onGrab && (lifted ? "cursor-grabbing" : "cursor-grab"))}
        onKeyDown={
          keys
            ? (e) => {
                const dir = ({ ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" } as const)[e.key as "ArrowLeft"];
                if (!dir) return;
                e.preventDefault();
                keys(dir);
              }
            : undefined
        }
        onPointerDown={onGrab}
        role={keys ? "group" : undefined}
        tabIndex={keys ? 0 : undefined}
      >
        {onGrab && <GripVerticalIcon aria-hidden="true" className={cn("-ms-1.5 size-3.5 shrink-0 text-muted-foreground transition-opacity", lifted ? "opacity-100" : "opacity-0 group-hover/panel:opacity-60")} />}
        <span className="text-muted-foreground">{icon}</span>
        <h2 className="font-medium text-sm">{title}</h2>
        {count !== undefined && <span className="rounded-full bg-muted px-1.5 text-muted-foreground text-xs tabular-nums">{count}</span>}
        {hint && <span className="truncate text-muted-foreground text-xs">{hint}</span>}
        <Button aria-label={`Hide ${title.toLowerCase()}`} className="ms-auto" onClick={onClose} size="icon-sm" variant="ghost">
          <XIcon />
        </Button>
      </header>
      {children}
    </aside>
  );
}
