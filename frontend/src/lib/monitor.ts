import { ActivityIcon, BarChart3Icon, CircleDollarSignIcon, GaugeIcon, LayoutDashboardIcon, type LucideIcon, ShieldCheckIcon, TriangleAlertIcon, WrenchIcon } from "lucide-react";

export type MonitorId = "overview" | "tools" | "usage" | "cost" | "approvals" | "errors" | "status";

export type MonitorItem = { id: MonitorId; label: string; description: string; icon: LucideIcon };

/** The one entry in the rail and the menu. Everything below is a page inside its window. */
export const ANALYTICS: MonitorItem = { id: "overview", label: "AI analytics", description: "What the agent did, what it used, and whether it is healthy", icon: BarChart3Icon };

export const MONITOR_ITEMS: MonitorItem[] = [
  { id: "overview", label: "Overview", description: "The whole picture: activity, tools, models and cost", icon: LayoutDashboardIcon },
  { id: "tools", label: "Tool calls", description: "Every step the agent took, how often it worked and how long it took", icon: WrenchIcon },
  { id: "usage", label: "Models & tokens", description: "Requests and tokens by model and day", icon: GaugeIcon },
  { id: "cost", label: "Cost", description: "What the tokens cost, from the prices you set", icon: CircleDollarSignIcon },
  { id: "approvals", label: "Approvals", description: "What the agent asked to do, and what you decided", icon: ShieldCheckIcon },
  { id: "errors", label: "Errors", description: "Failed runs and failed steps", icon: TriangleAlertIcon },
  { id: "status", label: "System", description: "Backend, database, browser, agent and vault, live", icon: ActivityIcon },
];

export const RANGES = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
] as const;

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
export const formatCompact = (n: number) => (Math.abs(n) < 1000 ? String(Math.round(n)) : compact.format(n));
export const formatInt = (n: number) => n.toLocaleString();
export const formatMs = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);
export const formatPercent = (part: number, whole: number) => (whole ? `${Math.round((part / whole) * 100)}%` : "–");

export function formatBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function formatUptime(seconds: number) {
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m ${seconds % 60}s` : `${seconds}s`;
}

/** Small amounts need more decimals ($0.0042), larger ones read as money ($12.40). */
export const formatUsd = (n: number) => `$${n < 1 && n > 0 ? n.toFixed(4) : n.toFixed(2)}`;
