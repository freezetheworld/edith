"use client";

// Charts for the monitor panels. One hue (the brand blue, a lighter step on dark), thin bars with a 4px rounded top and a
// 2px gap, recessive grid, no legend for a single series, hover for exact values, and every chart has a Table view.

import { useId, useState } from "react";
import { SegmentedControl } from "@/components/kit";
import { cn } from "@/lib/utils";

type Point = { day: string; value: number };

const dayLabel = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });

/** A section title with an optional Chart / Table switch. */
export function ChartCard({ title, note, table, children }: { title: string; note?: string; table?: React.ReactNode; children: React.ReactNode }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-medium text-sm">{title}</h3>
        {table && (
          <SegmentedControl aria-label={`${title} view`} onValueChange={setView} options={[{ value: "chart", label: "Chart" }, { value: "table", label: "Table" }]} size="sm" value={view} />
        )}
      </div>
      {view === "chart" || !table ? children : table}
      {note && <p className="text-muted-foreground text-xs">{note}</p>}
    </section>
  );
}

/** Columns over time. A day with nothing is a real zero, so it stays on the axis as an empty slot. */
export function DayBars({ data, format, unit, height = 132 }: { data: Point[]; format: (n: number) => string; unit: string; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  const max = Math.max(...data.map((d) => d.value), 0);
  const W = 640;
  const pad = { l: 4, r: 4, t: 8, b: 20 };
  const slot = (W - pad.l - pad.r) / data.length;
  const bar = Math.max(2, Math.min(slot - 2, 22)); // thin marks, a 2px surface gap between neighbours
  const plotH = height - pad.t - pad.b;
  const y = (v: number) => pad.t + plotH - (max ? (v / max) * plotH : 0);
  const total = data.reduce((a, d) => a + d.value, 0);
  const active = hover === null ? null : data[hover];

  return (
    <div className="relative">
      <svg aria-labelledby={`${id}-t`} className="w-full" role="img" viewBox={`0 0 ${W} ${height}`}>
        <title id={`${id}-t`}>{`${unit} per day: ${format(total)} in total over ${data.length} days`}</title>
        {[0, 0.5, 1].map((f) => (
          <line className="stroke-border" key={f} strokeDasharray={f === 0 ? undefined : "2 4"} x1={pad.l} x2={W - pad.r} y1={pad.t + plotH * (1 - f)} y2={pad.t + plotH * (1 - f)} />
        ))}
        {data.map((d, i) => {
          const x = pad.l + i * slot + (slot - bar) / 2;
          const top = y(d.value);
          const h = Math.max(pad.t + plotH - top, d.value > 0 ? 2 : 0);
          const r = Math.min(4, bar / 2, h);
          return (
            <g key={d.day}>
              {h > 0 && <path d={`M${x},${pad.t + plotH} V${pad.t + plotH - h + r} Q${x},${pad.t + plotH - h} ${x + r},${pad.t + plotH - h} H${x + bar - r} Q${x + bar},${pad.t + plotH - h} ${x + bar},${pad.t + plotH - h + r} V${pad.t + plotH} Z`} fill={hover === i ? "var(--foreground)" : "var(--chart-bar)"} style={{ transition: "fill 120ms" }} />}
              {/* A full-height column is the hit target, much bigger than the bar. */}
              <rect fill="transparent" height={height - pad.b} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} width={slot} x={pad.l + i * slot} y={0} />
            </g>
          );
        })}
        {[0, Math.floor((data.length - 1) / 2), data.length - 1].map((i, k) => (
          <text className="fill-muted-foreground" fontSize="10" key={i} textAnchor={k === 0 ? "start" : k === 2 ? "end" : "middle"} x={k === 0 ? pad.l : k === 2 ? W - pad.r : pad.l + i * slot + slot / 2} y={height - 5}>
            {data[i] ? dayLabel(data[i]!.day) : ""}
          </text>
        ))}
      </svg>
      {active && (
        <div className="pointer-events-none absolute top-0 z-10 -translate-x-1/2 rounded-lg bg-popover px-2.5 py-1.5 text-xs shadow-md ring-1 ring-border" style={{ left: `${((pad.l + (hover! + 0.5) * slot) / W) * 100}%` }}>
          <div className="text-muted-foreground">{dayLabel(active.day)}</div>
          <div className="font-medium tabular-nums">{format(active.value)} {unit}</div>
        </div>
      )}
    </div>
  );
}

export function DayTable({ data, format, unit }: { data: Point[]; format: (n: number) => string; unit: string }) {
  return (
    <div className="max-h-56 overflow-auto rounded-lg border">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-muted text-start"><tr><th className="px-3 py-1.5 text-start font-medium">Day</th><th className="px-3 py-1.5 text-end font-medium">{unit}</th></tr></thead>
        <tbody>{[...data].reverse().map((d) => <tr className="border-t" key={d.day}><td className="px-3 py-1.5">{dayLabel(d.day)}</td><td className="px-3 py-1.5 text-end tabular-nums">{format(d.value)}</td></tr>)}</tbody>
      </table>
    </div>
  );
}

/** Ranked horizontal bars: largest first, one hue, the value at the end. For comparing and reading close values. */
export function RankedBars({ rows, format, empty = "Nothing to show yet." }: { rows: { name: string; value: number; hint?: string }[]; format: (n: number) => string; empty?: string }) {
  const max = Math.max(...rows.map((r) => r.value), 0);
  if (rows.length === 0) return <p className="rounded-lg border border-dashed p-4 text-center text-muted-foreground text-sm">{empty}</p>;
  return (
    <ul className="flex flex-col gap-1.5">
      {rows.map((r) => (
        <li className="group grid grid-cols-[minmax(7rem,12rem)_1fr_auto] items-center gap-3 text-sm" key={r.name} title={r.hint}>
          <span className="truncate">{r.name}</span>
          <span className="h-2.5 overflow-hidden rounded-e-[4px] bg-[var(--chart-bar-muted)]">
            <span className="block h-full rounded-e-[4px] bg-[var(--chart-bar)] motion-safe:transition-[width] motion-safe:duration-700" style={{ width: `${max ? Math.max((r.value / max) * 100, r.value > 0 ? 1.5 : 0) : 0}%` }} />
          </span>
          <span className="text-end text-muted-foreground tabular-nums group-hover:text-foreground">{format(r.value)}</span>
        </li>
      ))}
    </ul>
  );
}

/** One whole split into a few named parts. Each part carries an icon and a label, so colour is never the only signal. */
export function OutcomeBar({ parts }: { parts: { label: string; value: number; tone: "success" | "warning" | "danger" | "neutral"; icon: React.ReactNode }[] }) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  const fill = { success: "bg-success", warning: "bg-warning", danger: "bg-destructive", neutral: "bg-muted-foreground/40" } as const;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full" role="img" aria-label={parts.map((p) => `${p.label} ${p.value}`).join(", ")}>
        {total === 0 ? <span className="h-full w-full bg-muted" /> : parts.filter((p) => p.value > 0).map((p) => <span className={cn("h-full first:rounded-s-full last:rounded-e-full", fill[p.tone])} key={p.label} style={{ width: `${(p.value / total) * 100}%` }} />)}
      </div>
      <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {parts.map((p) => (
          <li className="flex items-center gap-1.5" key={p.label}>{p.icon}<span>{p.label}</span><span className="text-muted-foreground tabular-nums">{p.value}</span></li>
        ))}
      </ul>
    </div>
  );
}
