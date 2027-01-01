"use client";

import { ChevronRightIcon } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/utils";

const scalar = (value: unknown) => {
  if (typeof value === "string") return <span className="text-success-foreground [overflow-wrap:anywhere]">“{value}”</span>;
  if (typeof value === "number") return <span className="text-warning-foreground">{String(value)}</span>;
  return <span className="text-muted-foreground">{String(value)}</span>;
};

function Node({ name, value, depth }: { name?: string; value: unknown; depth: number }) {
  const composite = typeof value === "object" && value !== null;
  const [open, setOpen] = useState(depth < 2);
  const label = name !== undefined && <span className="text-foreground">{name}: </span>;
  if (!composite) return <div className="ps-4">{label}{scalar(value)}</div>;
  const entries = Array.isArray(value) ? value.map((v, i) => [String(i), v] as const) : Object.entries(value as object);
  const summary = Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`;
  return (
    <div>
      <button aria-expanded={open} className="flex items-center gap-0.5 rounded-sm text-start outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setOpen(!open)} type="button">
        <ChevronRightIcon className={cn("size-3.5 text-muted-foreground motion-control", open && "rotate-90")} />
        {label}
        <span className="text-muted-foreground">{summary}</span>
      </button>
      {open && (
        <div className="ms-1.5 border-s ps-2">
          {entries.map(([key, child]) => (
            <Node depth={depth + 1} key={key} name={key} value={child} />
          ))}
        </div>
      )}
    </div>
  );
}

export function JsonTree({ value }: { value: unknown }) {
  return (
    <div className="max-h-96 overflow-auto p-3 font-mono text-xs leading-relaxed">
      <Node depth={0} value={value} />
    </div>
  );
}
