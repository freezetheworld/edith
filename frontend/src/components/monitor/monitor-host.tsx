"use client";

// AI analytics: one button in the rail, and the large centered window it opens with a page for each report.

import { SettingsIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useMemo, useState } from "react";
import { useConnected, useLiveUpdates, useSessions } from "@/components/agent-events";
import { SegmentedControl, StatusBadge, StatusDot } from "@/components/kit";
import { Dialog, DialogDescription, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { ANALYTICS, MONITOR_ITEMS, type MonitorId, RANGES } from "@/lib/monitor";
import { isCurrent, NAV, SETTINGS } from "@/lib/nav";
import { PhonesButton } from "@/components/phones/phones-window";
import { ChannelsButton } from "@/components/channels/channels-window";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";
import { OverviewPanel } from "./overview";
import { VersionBadge } from "./version-badge";
import { ApprovalsPanel, CostPanel, ErrorsPanel, StatusPanel, ToolsPanel, UsagePanel } from "./panels";

type Value = { open: (id: MonitorId) => void; active: MonitorId | null };
const Context = createContext<Value | null>(null);

export function useMonitor(): Value {
  const value = useContext(Context);
  if (!value) throw new Error("useMonitor needs <MonitorProvider>");
  return value;
}

export function MonitorProvider({ children }: { children: React.ReactNode }) {
  const { revision, connected } = useLiveUpdates();
  const [active, setActive] = useState<MonitorId | null>(null);
  const [range, setRange] = useLocalSetting<"7" | "30" | "90">("monitor-days", "30");
  const value = useMemo<Value>(() => ({ active, open: setActive }), [active]);
  const days = Number(range);
  const close = () => setActive(null);
  const item = MONITOR_ITEMS.find((i) => i.id === active);
  const Panel = {
    overview: () => <OverviewPanel close={close} days={days} go={setActive} live={revision} />,
    status: () => <StatusPanel live={revision} />,
    tools: () => <ToolsPanel close={close} days={days} live={revision} />,
    usage: () => <UsagePanel close={close} days={days} live={revision} />,
    cost: () => <CostPanel close={close} days={days} live={revision} />,
    approvals: () => <ApprovalsPanel close={close} days={days} live={revision} />,
    errors: () => <ErrorsPanel close={close} days={days} live={revision} />,
  }[active ?? "overview"];

  return (
    <Context.Provider value={value}>
      {children}
      <Dialog onOpenChange={(open) => !open && close()} open={!!item}>
        <DialogPopup className="h-[min(92dvh,64rem)] w-[min(96vw,100rem)] max-w-none overflow-hidden">
          {item && (
            <>
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b px-5 py-3 pr-14">
                <div className="flex min-w-0 items-center gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-brand-soft text-brand"><ANALYTICS.icon className="size-5" strokeWidth={1.6} /></span>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <DialogTitle className="font-heading font-semibold text-lg">{ANALYTICS.label}</DialogTitle>
                      <StatusBadge dot label={connected ? "Live" : "Reconnecting"} live={connected} size="sm" tone={connected ? "success" : "warning"} />
                    </div>
                    <DialogDescription className="truncate text-xs">{item.description}</DialogDescription>
                  </div>
                </div>
                {item.id !== "status" && <SegmentedControl aria-label="Time range" onValueChange={setRange} options={RANGES.map((r) => ({ value: r.value, label: r.label }))} size="sm" value={range} />}
              </div>
              <div className="flex min-h-0 flex-1 flex-col md:flex-row">
                <nav aria-label="AI analytics pages" className="flex shrink-0 gap-1 overflow-x-auto border-b p-2 md:w-48 md:flex-col md:overflow-x-visible md:border-e md:border-b-0">
                  {MONITOR_ITEMS.map((page) => (
                    <button
                      aria-current={page.id === item.id ? "page" : undefined}
                      className={cn("flex shrink-0 items-center gap-2.5 rounded-lg px-2.5 py-2 text-start text-sm outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring", page.id === item.id ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:bg-accent/50 hover:text-foreground")}
                      key={page.id}
                      onClick={() => setActive(page.id)}
                      type="button"
                    >
                      <page.icon className="size-4 shrink-0" strokeWidth={1.6} />
                      {page.label}
                    </button>
                  ))}
                </nav>
                <div className="min-h-0 min-w-0 flex-1 overflow-y-auto p-5" key={item.id}>
                  <div className="anim-rise">{Panel()}</div>
                </div>
              </div>
            </>
          )}
        </DialogPopup>
      </Dialog>
    </Context.Provider>
  );
}

/** The icon-only rail at the far left of everything: every page, analytics with a live health light, and settings. */
export function MonitorRail() {
  const sessions = useSessions();
  const connected = useConnected();
  const { open, active } = useMonitor();
  const pathname = usePathname();
  const settingsActive = isCurrent(pathname, SETTINGS.href);
  const running = sessions.some((s) => s.status === "running");
  const waiting = sessions.some((s) => s.status === "waiting");
  const tone: Tone = !connected ? "danger" : waiting ? "warning" : running ? "info" : "success";
  const text = !connected ? "Backend not reachable" : waiting ? "An agent is waiting for you" : running ? "An agent is working" : "All systems running";
  const Icon = ANALYTICS.icon;
  const button = "relative flex size-9 items-center justify-center rounded-lg text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring";
  return (
    <aside aria-label="Main navigation" className="sticky top-0 flex h-dvh w-11 shrink-0 flex-col items-center gap-1 border-e bg-background py-1">
      <Tooltip>
        <TooltipTrigger
          render={
            <button
              aria-current={active ? "true" : undefined}
              aria-label={`${ANALYTICS.label}. ${text}`}
              className={cn(button, active && "bg-accent text-foreground")}
              onClick={() => open("overview")}
              type="button"
            />
          }
        >
          <Icon className="size-4" strokeWidth={1.6} />
          <StatusDot className="absolute end-1 top-1 size-1.5" live={tone === "info" || tone === "warning"} tone={tone} />
        </TooltipTrigger>
        <TooltipPopup side="right" sideOffset={10}>
          <span className="flex max-w-56 flex-col gap-0.5 text-start">
            <span className="font-medium">{ANALYTICS.label}</span>
            <span className="text-xs opacity-80">{text}</span>
          </span>
        </TooltipPopup>
      </Tooltip>
      {NAV.map((item) => {
        const PageIcon = item.icon;
        const current = isCurrent(pathname, item.href);
        return (
          <Tooltip key={item.href}>
            <TooltipTrigger
              render={
                <Link
                  aria-current={current ? "page" : undefined}
                  aria-label={item.label}
                  className={cn(button, current && "bg-accent text-foreground")}
                  href={item.href}
                />
              }
            >
              <PageIcon className="size-4" strokeWidth={1.6} />
            </TooltipTrigger>
            <TooltipPopup side="right" sideOffset={10}>
              <span className="flex max-w-56 flex-col gap-0.5 text-start">
                <span className="font-medium">{item.label}</span>
                {item.description && <span className="text-xs opacity-80">{item.description}</span>}
              </span>
            </TooltipPopup>
          </Tooltip>
        );
      })}
      <PhonesButton />
      <ChannelsButton />
      <Tooltip>
        <TooltipTrigger
          render={
            <Link
              aria-current={settingsActive ? "page" : undefined}
              aria-label={SETTINGS.label}
              className={cn(button, settingsActive && "bg-accent text-foreground")}
              href={SETTINGS.href}
            />
          }
        >
          <SettingsIcon className="size-4" strokeWidth={1.6} />
        </TooltipTrigger>
        <TooltipPopup side="right" sideOffset={10}>
          <span className="flex max-w-56 flex-col gap-0.5 text-start">
            <span className="font-medium">{SETTINGS.label}</span>
            <span className="text-xs opacity-80">{SETTINGS.description}</span>
          </span>
        </TooltipPopup>
      </Tooltip>
      <VersionBadge />
    </aside>
  );
}
