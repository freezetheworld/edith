"use client";

import { ActivityIcon, CpuIcon, HardDriveIcon, MemoryStickIcon, ZapIcon } from "lucide-react";
import { useId, useState } from "react";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/utils";

/* ---------- data ---------- */

type Sample = {
  t: number;
  cpu: number;
  cores: number[];
  freq_mhz: number | null;
  mem: number;
  mem_used: number;
  mem_total: number;
  mem_cached: number;
  swap: number;
  swap_used: number;
  swap_total: number;
  net_rx: number;
  net_tx: number;
  disk_read: number;
  disk_write: number;
  gpu: number | null;
  gpu_mem: number | null;
  temps: { cpu?: number; nvme?: number };
};

type Gpu = { name: string; util: number | null; mem_used: number; mem_total: number; temp: number | null; power: number | null; power_limit: number | null; fan: number | null };

type Stats = {
  host: string;
  os: string;
  cpu_name: string;
  cores_logical: number;
  cores_physical: number;
  uptime_s: number;
  load: number[];
  disk: { used: number; total: number; percent: number };
  gpu: Gpu | null;
  latest: Sample | null;
  history: Sample[];
  processes: { pid: number; name: string; cpu: number; rss: number }[];
};

type CheckState = "ok" | "warn" | "down" | "idle";
type Health = { overall: CheckState; checks: { name: string; state: CheckState; detail: string; ms: number }[]; backend_uptime_s: number };

/* ---------- formatting ---------- */

const COLOR = {
  cpu: "var(--brand)",
  mem: "#8b5cf6",
  gpu: "#14b8a6",
  rx: "#14b8a6",
  tx: "#8b5cf6",
};

function bytes(n: number, digits = 1): string {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
  return `${(n / 1024 ** i).toFixed(i === 0 ? 0 : digits)} ${units[i]}`;
}

const rate = (n: number) => `${bytes(n)}/s`;

function uptime(s: number): string {
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

/** Load colour: the series colour while healthy, warning past 75%, danger past 90%. */
function heat(pct: number | null | undefined, base: string): string {
  if (pct == null) return "var(--muted-foreground)";
  return pct >= 90 ? "var(--destructive)" : pct >= 75 ? "var(--warning)" : base;
}

function tempTone(c: number | null | undefined, warn = 80, hot = 90): string {
  if (c == null) return "text-muted-foreground";
  return c >= hot ? "text-destructive-foreground" : c >= warn ? "text-warning-foreground" : "text-foreground";
}

const STATE_DOT: Record<CheckState, string> = {
  ok: "bg-success",
  warn: "bg-warning",
  down: "bg-destructive",
  idle: "bg-muted-foreground/50",
};

const STATE_LABEL: Record<CheckState, string> = { ok: "All systems healthy", warn: "Needs attention", down: "Something is down", idle: "Idle" };

/* ---------- primitives ---------- */

/** A filled line chart over the last two minutes. Values are 0..max; the newest sample sits at the right edge. */
function Spark({ series, max = 100, height = 44, className }: { series: { values: number[]; color: string; fill?: boolean }[]; max?: number; height?: number; className?: string }) {
  const id = useId();
  const W = 240;
  const len = Math.max(2, ...series.map((s) => s.values.length));
  const top = Math.max(max, ...series.flatMap((s) => s.values)) || 1;
  const path = (values: number[]) => {
    const offset = len - values.length;
    return values.map((v, i) => `${i ? "L" : "M"}${(((i + offset) / (len - 1)) * W).toFixed(1)},${(height - (v / top) * (height - 2) - 1).toFixed(1)}`).join(" ");
  };
  return (
    <svg aria-hidden="true" className={cn("block w-full overflow-visible", className)} height={height} preserveAspectRatio="none" viewBox={`0 0 ${W} ${height}`}>
      <defs>
        {series.map((s, i) => (
          <linearGradient id={`${id}-${i}`} key={i} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor={s.color} stopOpacity="0.35" />
            <stop offset="100%" stopColor={s.color} stopOpacity="0" />
          </linearGradient>
        ))}
      </defs>
      {[0.25, 0.5, 0.75].map((f) => (
        <line key={f} stroke="currentColor" strokeDasharray="2 4" strokeOpacity="0.08" vectorEffect="non-scaling-stroke" x1="0" x2={W} y1={height * f} y2={height * f} />
      ))}
      {series.map((s, i) =>
        s.values.length > 1 ? (
          <g key={i}>
            {s.fill !== false && <path d={`${path(s.values)} L${W},${height} L${(((len - s.values.length) / (len - 1)) * W).toFixed(1)},${height} Z`} fill={`url(#${id}-${i})`} />}
            <path d={path(s.values)} fill="none" stroke={s.color} strokeLinejoin="round" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
          </g>
        ) : null,
      )}
    </svg>
  );
}

/** A small radial dial with the value in the middle; the arc eases to each new reading. */
function Gauge({ value, color, label, sub, icon: Icon }: { value: number | null; color: string; label: string; sub: string; icon: typeof CpuIcon }) {
  const r = 21;
  const c = 2 * Math.PI * r;
  const arc = 0.75; // a 270° dial, open at the bottom
  const pct = value == null ? 0 : Math.max(0, Math.min(100, value));
  const stroke = heat(value, color);
  return (
    <div className="flex items-center gap-2 rounded-lg border bg-background/40 p-1.5 pe-2" title={`${label}: ${sub}`}>
      <div className="relative size-[52px] shrink-0">
        <svg className="size-full rotate-[135deg]" viewBox="0 0 52 52">
          <circle cx="26" cy="26" fill="none" r={r} stroke="currentColor" strokeDasharray={`${c * arc} ${c}`} strokeLinecap="round" strokeOpacity="0.1" strokeWidth="4.5" />
          <circle
            className="transition-[stroke-dasharray,stroke] duration-700 ease-out"
            cx="26"
            cy="26"
            fill="none"
            r={r}
            stroke={stroke}
            strokeDasharray={`${(c * arc * pct) / 100} ${c}`}
            strokeLinecap="round"
            strokeWidth="4.5"
            style={{ filter: `drop-shadow(0 0 4px color-mix(in oklab, ${stroke} 55%, transparent))` }}
          />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center font-heading font-semibold text-[13px] tabular-nums">{value == null ? "—" : Math.round(pct)}</span>
        <Icon className="-translate-x-1/2 absolute bottom-0 left-1/2 size-3 text-muted-foreground" />
      </div>
      <div className="min-w-0 leading-tight">
        <div className="font-medium text-xs">{label}</div>
        <div className="truncate text-[10px] text-muted-foreground tabular-nums">{sub}</div>
      </div>
    </div>
  );
}

function Bar({ value, color, className }: { value: number; color: string; className?: string }) {
  return (
    <span className={cn("relative block h-1 overflow-hidden rounded-full bg-foreground/10", className)}>
      <span className="absolute inset-y-0 left-0 rounded-full transition-[width,background-color] duration-700 ease-out" style={{ width: `${Math.max(2, Math.min(100, value))}%`, background: heat(value, color) }} />
    </span>
  );
}

function Legend({ color, label, value }: { color: string; label: string; value: string }) {
  return (
    <span className="flex items-center gap-1.5 text-[11px]">
      <span className="size-2 rounded-full" style={{ background: color }} />
      <span className="text-muted-foreground">{label}</span>
      <span className="font-medium tabular-nums">{value}</span>
    </span>
  );
}

/* ---------- the navbar chip ---------- */

function Chip({ s, health }: { s: Stats | null; health: Health | null }) {
  const now = s?.latest;
  const cpu = s?.history.slice(-30).map((x) => x.cpu) ?? [];
  const overall = health?.overall ?? "idle";
  return (
    <>
      <span className="relative flex size-2 shrink-0">
        {overall !== "ok" && overall !== "idle" && <span className={cn("live-ping absolute inset-0 rounded-full", STATE_DOT[overall])} />}
        <span className={cn("relative size-2 rounded-full", STATE_DOT[overall])} />
      </span>
      <span className="flex items-center gap-1 tabular-nums">
        <CpuIcon className="size-3" />
        <span className="w-7 text-end">{now ? `${Math.round(now.cpu)}%` : "…"}</span>
      </span>
      <span className="h-3.5 w-10 max-xl:hidden">{cpu.length > 1 && <Spark height={14} max={100} series={[{ values: cpu, color: heat(now?.cpu, COLOR.cpu) }]} />}</span>
      <span className="h-3 w-px bg-border" />
      <span className="flex items-center gap-1 tabular-nums">
        <MemoryStickIcon className="size-3" />
        <span className="w-7 text-end">{now ? `${Math.round(now.mem)}%` : "…"}</span>
      </span>
      {now?.gpu != null && (
        <>
          <span className="h-3 w-px bg-border max-xl:hidden" />
          <span className="flex items-center gap-1 tabular-nums max-xl:hidden">
            <ZapIcon className="size-3" />
            <span className="w-7 text-end">{Math.round(now.gpu)}%</span>
          </span>
        </>
      )}
    </>
  );
}

/* ---------- the panel ---------- */

type Tab = "overview" | "health" | "processes";

/** A labelled number with an optional tiny graph: the compact tile on the Overview tab. */
function Tile({ label, value, sub, valueClass, children }: { label: string; value: React.ReactNode; sub?: React.ReactNode; valueClass?: string; children?: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-md border bg-background/40 px-2 py-1.5">
      <div className="text-[10px] text-muted-foreground">{label}</div>
      <div className={cn("truncate font-heading font-semibold text-sm tabular-nums leading-snug", valueClass)}>{value}</div>
      {sub && <div className="truncate text-[10px] text-muted-foreground tabular-nums">{sub}</div>}
      {children}
    </div>
  );
}

function Panel({ s, health }: { s: Stats | null; health: Health | null }) {
  const [tab, setTab] = useState<Tab>("overview");
  if (!s?.latest) {
    return (
      <div className="flex h-40 items-center justify-center gap-2 text-muted-foreground text-sm">
        <ActivityIcon className="size-4 animate-pulse" /> Reading the machine…
      </div>
    );
  }
  const now = s.latest;
  const h = s.history;
  const gpu = s.gpu;
  const overall = health?.overall ?? "idle";
  const issues = health?.checks.filter((c) => c.state === "warn" || c.state === "down").length ?? 0;
  const tabs: { id: Tab; label: React.ReactNode }[] = [
    { id: "overview", label: "Overview" },
    {
      id: "health",
      label: (
        <span className="flex items-center gap-1.5">
          <span className={cn("size-1.5 rounded-full", STATE_DOT[overall])} />
          Health{issues > 0 && <span className="tabular-nums">· {issues}</span>}
        </span>
      ),
    },
    { id: "processes", label: "Processes" },
  ];

  return (
    <div className="grid gap-2">
      {/* identity */}
      <div className="flex items-baseline justify-between gap-3">
        <div className="min-w-0 truncate text-xs">
          <span className="font-heading font-semibold text-sm">{s.host}</span>
          <span className="text-muted-foreground"> · {s.cpu_name.replace(/ \d+-Core Processor$/, "")}{gpu ? ` · ${gpu.name}` : ""}</span>
        </div>
        <div className="shrink-0 text-[10px] text-muted-foreground tabular-nums" title={s.load.length ? `load ${s.load.join(" · ")}` : undefined}>
          up {uptime(s.uptime_s)}
        </div>
      </div>

      {/* dials */}
      <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
        <Gauge color={COLOR.cpu} icon={CpuIcon} label="CPU" sub={now.freq_mhz ? `${(now.freq_mhz / 1000).toFixed(1)} GHz${now.temps.cpu ? ` · ${Math.round(now.temps.cpu)}°` : ""}` : "—"} value={now.cpu} />
        <Gauge color={COLOR.mem} icon={MemoryStickIcon} label="RAM" sub={`${bytes(now.mem_used)} / ${bytes(now.mem_total, 0)}`} value={now.mem} />
        <Gauge color={COLOR.gpu} icon={ZapIcon} label="GPU" sub={gpu ? `${gpu.temp != null ? `${gpu.temp}° · ` : ""}${Math.round(gpu.power ?? 0)} W` : "none"} value={now.gpu} />
        <Gauge color="var(--foreground)" icon={HardDriveIcon} label="Disk" sub={`${bytes(s.disk.total - s.disk.used, 0)} free`} value={s.disk.percent} />
      </div>

      {/* tabs */}
      <div className="flex gap-0.5 rounded-lg border bg-background/40 p-0.5 text-xs">
        {tabs.map((t) => (
          <button
            className={cn("flex-1 rounded-md px-2 py-1 text-muted-foreground outline-none motion-control hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring", tab === t.id && "bg-accent text-foreground")}
            key={t.id}
            onClick={() => setTab(t.id)}
            type="button"
          >
            <span className="flex justify-center">{t.label}</span>
          </button>
        ))}
      </div>

      {tab === "overview" && (
        <div className="grid gap-2">
          <div className="rounded-lg border bg-background/40 px-2.5 pt-2 pb-1.5">
            <div className="mb-1 flex items-center justify-between gap-2">
              <span className="text-[10px] text-muted-foreground uppercase tracking-wider">2 min</span>
              <div className="flex gap-3">
                <Legend color={COLOR.cpu} label="CPU" value={`${Math.round(now.cpu)}%`} />
                <Legend color={COLOR.mem} label="RAM" value={`${Math.round(now.mem)}%`} />
                {now.gpu != null && <Legend color={COLOR.gpu} label="GPU" value={`${Math.round(now.gpu)}%`} />}
              </div>
            </div>
            <Spark
              height={44}
              series={[
                { values: h.map((x) => x.mem), color: COLOR.mem },
                ...(now.gpu != null ? [{ values: h.map((x) => x.gpu ?? 0), color: COLOR.gpu, fill: false }] : []),
                { values: h.map((x) => x.cpu), color: COLOR.cpu },
              ]}
            />
            <div className="mt-1.5 flex h-5 items-end gap-[2px]" title="CPU threads">
              {now.cores.map((v, i) => (
                <div className="relative h-full flex-1 overflow-hidden rounded-[2px] bg-foreground/[0.06]" key={i} title={`Thread ${i}: ${v}%`}>
                  <div className="absolute inset-x-0 bottom-0 transition-[height,background-color] duration-700 ease-out" style={{ height: `${Math.max(4, v)}%`, background: heat(v, COLOR.cpu) }} />
                </div>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-3 gap-1.5">
            <Tile label="Swap" sub={now.swap_total ? `of ${bytes(now.swap_total, 0)}` : undefined} value={now.swap_total ? bytes(now.swap_used) : "off"} valueClass={now.swap >= 75 ? "text-warning-foreground" : undefined}>
              {now.swap_total > 0 && <Bar className="mt-1" color={COLOR.mem} value={now.swap} />}
            </Tile>
            <Tile label="VRAM" sub={gpu ? `of ${bytes(gpu.mem_total, 0)}` : undefined} value={gpu ? bytes(gpu.mem_used) : "—"}>
              {gpu && <Bar className="mt-1" color={COLOR.gpu} value={now.gpu_mem ?? 0} />}
            </Tile>
            <Tile label="Temps" sub={now.temps.nvme != null ? `SSD ${Math.round(now.temps.nvme)}°` : undefined} value={
              <span>
                <span className={tempTone(now.temps.cpu)}>{now.temps.cpu != null ? `${Math.round(now.temps.cpu)}°` : "—"}</span>
                <span className="text-[10px] text-muted-foreground"> cpu </span>
                <span className={tempTone(gpu?.temp, 78, 87)}>{gpu?.temp != null ? `${gpu.temp}°` : ""}</span>
                {gpu?.temp != null && <span className="text-[10px] text-muted-foreground"> gpu</span>}
              </span>
            } />
            <Tile label="Network ↓ / ↑" value={`${rate(now.net_rx)}`} sub={`↑ ${rate(now.net_tx)}`}>
              <Spark className="mt-0.5" height={14} max={Math.max(1, ...h.map((x) => Math.max(x.net_rx, x.net_tx)))} series={[{ values: h.slice(-60).map((x) => x.net_rx), color: COLOR.rx }, { values: h.slice(-60).map((x) => x.net_tx), color: COLOR.tx, fill: false }]} />
            </Tile>
            <Tile label="Disk read / write" value={rate(now.disk_read)} sub={`W ${rate(now.disk_write)}`}>
              <Spark className="mt-0.5" height={14} max={Math.max(1, ...h.map((x) => Math.max(x.disk_read, x.disk_write)))} series={[{ values: h.slice(-60).map((x) => x.disk_read), color: COLOR.rx }, { values: h.slice(-60).map((x) => x.disk_write), color: COLOR.tx, fill: false }]} />
            </Tile>
            <Tile label="Load 1 / 5 / 15" sub={`${s.cores_physical}C / ${s.cores_logical}T`} value={s.load.length ? s.load.map((x) => x.toFixed(1)).join(" ") : "—"} />
          </div>
        </div>
      )}

      {tab === "health" && (
        <div className="grid gap-0.5 rounded-lg border bg-background/40 p-1.5">
          <div className="flex items-center gap-1.5 px-1.5 pb-1 text-[11px]">
            <span className={cn("size-1.5 rounded-full", STATE_DOT[overall])} />
            {STATE_LABEL[overall]}
          </div>
          {(health?.checks ?? []).map((c) => (
            <div className="flex min-w-0 items-center gap-2 rounded-md px-1.5 py-1 hover:bg-accent" key={c.name} title={`${c.detail} · ${c.ms} ms`}>
              <span className="relative flex size-1.5 shrink-0">
                {c.state === "down" && <span className={cn("live-ping absolute inset-0 rounded-full", STATE_DOT[c.state])} />}
                <span className={cn("relative size-1.5 rounded-full", STATE_DOT[c.state])} />
              </span>
              <span className="w-28 shrink-0 font-medium text-xs">{c.name}</span>
              <span className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground">{c.detail}</span>
              <span className="shrink-0 text-[10px] text-muted-foreground tabular-nums">{c.ms} ms</span>
            </div>
          ))}
          {!health && <div className="px-1.5 text-muted-foreground text-xs">Checking…</div>}
        </div>
      )}

      {tab === "processes" && (
        <div className="rounded-lg border bg-background/40 px-2.5 py-1.5">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-[10px] text-muted-foreground">
                <th className="pb-1 text-start font-normal">Name</th>
                <th className="w-24 pb-1 text-end font-normal">CPU</th>
                <th className="w-20 pb-1 text-end font-normal">Memory</th>
              </tr>
            </thead>
            <tbody>
              {[...s.processes].sort((a, b) => b.cpu - a.cpu || b.rss - a.rss).slice(0, 10).map((p) => (
                <tr className="border-t border-dashed" key={p.pid}>
                  <td className="max-w-0 truncate py-1 pe-2"><span className="font-medium">{p.name}</span> <span className="text-[10px] text-muted-foreground tabular-nums">{p.pid}</span></td>
                  <td className="py-1">
                    <div className="flex items-center justify-end gap-1.5 tabular-nums">
                      <Bar className="w-10" color={COLOR.cpu} value={p.cpu} />
                      <span className="w-9 text-end">{p.cpu.toFixed(1)}%</span>
                    </div>
                  </td>
                  <td className="py-1 text-end tabular-nums">{bytes(p.rss)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** Live vitals in the navbar: CPU / RAM / GPU at a glance, health colour on the dot, and the full panel on click. */
export function SystemPulse() {
  const [open, setOpen] = useState(false);
  const stats = useApi<Stats>("/system/stats", { pollMs: open ? 1_000 : 3_000 });
  const health = useApi<Health>("/system/health", { pollMs: open ? 5_000 : 20_000 });
  const overall = health.data?.overall;
  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger
        aria-label="System stats and health"
        className={cn(
          "hidden h-7 items-center gap-2 rounded-full border px-2.5 text-muted-foreground text-xs outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring md:flex",
          open && "bg-accent text-foreground",
          overall === "down" && "border-destructive/50",
        )}
      >
        <Chip health={health.data} s={stats.data} />
      </PopoverTrigger>
      <PopoverPopup align="end" className="w-[min(500px,calc(100vw-16px))]" sideOffset={8} viewportClassName="max-h-[calc(100dvh-4.5rem)]">
        {stats.error && !stats.data ? <div className="p-6 text-center text-muted-foreground text-sm">Could not read the machine: {stats.error}</div> : <Panel health={health.data} s={stats.data} />}
      </PopoverPopup>
    </Popover>
  );
}
