"use client";

import { useRef, useState } from "react";
import { Icon } from "@/components/icon";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { useNow } from "@/hooks/use-now";
import { dateFormat, timeAgo } from "@/lib/format";
import { TONE_TEXT, type Tone } from "@/lib/status";
import { cn } from "@/lib/utils";

export function SectionHeading({ children, action, className }: { children: React.ReactNode; action?: React.ReactNode; className?: string }) {
  return (
    <div className={cn("flex items-center justify-between gap-3", className)}>
      <h2 className="font-medium text-2xs text-muted-foreground uppercase tracking-wider">{children}</h2>
      {action}
    </div>
  );
}

export function Section({ title, description, action, children, className }: { title: string; description?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn("flex flex-col gap-3", className)}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h2 className="font-semibold text-sm">{title}</h2>
          {description && <p className="text-muted-foreground text-xs">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export function DetailLayout({ children, side, sideWidth = "20rem", className }: { children: React.ReactNode; side?: React.ReactNode; sideWidth?: string; className?: string }) {
  return (
    <div className={cn("grid items-start gap-6", side && "lg:grid-cols-[minmax(0,1fr)_var(--side)]", className)} style={{ "--side": sideWidth } as React.CSSProperties}>
      <div className="flex min-w-0 flex-col gap-6">{children}</div>
      {side && <aside className="flex min-w-0 flex-col gap-4">{side}</aside>}
    </div>
  );
}

export function SidePanel({ title, action, children, className }: { title: string; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn("flex flex-col gap-3 rounded-xl border bg-card p-4", className)}>
      <SectionHeading action={action}>{title}</SectionHeading>
      {children}
    </section>
  );
}

export type KeyValue = { label: string; value: React.ReactNode; mono?: boolean };

export function KeyValueList({ items, className }: { items: KeyValue[]; className?: string }) {
  return (
    <dl className={cn("flex flex-col gap-2 text-sm", className)}>
      {items.map((item) => (
        <div className="flex items-baseline justify-between gap-4" key={item.label}>
          <dt className="shrink-0 text-muted-foreground">{item.label}</dt>
          <dd className={cn("min-w-0 break-words text-end", item.mono && "font-mono text-xs")}>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function StatTile({ label, value, hint, tone, className }: { label: string; value: React.ReactNode; hint?: React.ReactNode; tone?: Tone; className?: string }) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1 rounded-xl border bg-card px-4 py-3", className)}>
      <span className="truncate text-muted-foreground text-xs">{label}</span>
      <span className={cn("font-semibold text-xl tabular-nums", tone && TONE_TEXT[tone])}>{value}</span>
      {hint && <span className="truncate text-muted-foreground text-xs">{hint}</span>}
    </div>
  );
}

export function StatRow({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]", className)}>{children}</div>;
}

export function CopyableId({ value, label = "Copy", display, className }: { value: string; label?: string; display?: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  return (
    <button
      aria-label={`${label}: ${value}`}
      className={cn("group inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-sm font-mono text-xs outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring", className)}
      onClick={() => {
        void navigator.clipboard?.writeText(value).then(() => {
          setCopied(true);
          if (timer.current) clearTimeout(timer.current);
          timer.current = setTimeout(() => setCopied(false), 1500);
        });
      }}
      type="button"
    >
      <span className="truncate">{display ?? value}</span>
      <Icon className={cn("shrink-0", copied ? "text-success-foreground" : "text-muted-foreground opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100")} name={copied ? "tickCircle" : "copy"} size={12} />
    </button>
  );
}

const ABSOLUTE = { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short" } as const;

export function Timestamp({ iso, never = "Never", absolute, className }: { iso: string | null | undefined; never?: string; absolute?: boolean; className?: string }) {
  const now = useNow(Boolean(iso) && !absolute);
  if (!iso) return <span className={cn("text-muted-foreground", className)}>{never}</span>;
  const full = dateFormat(ABSOLUTE).format(new Date(iso));
  if (absolute) {
    return (
      <time className={cn("tabular-nums", className)} dateTime={iso}>
        {dateFormat({ day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(iso))}
      </time>
    );
  }
  return (
    <Tooltip>
      <TooltipTrigger render={<button className={cn("cursor-default rounded-sm tabular-nums outline-none focus-visible:ring-2 focus-visible:ring-ring", className)} type="button" />}>
        <time dateTime={iso}>{timeAgo(iso, now, never)}</time>
      </TooltipTrigger>
      <TooltipPopup>{full}</TooltipPopup>
    </Tooltip>
  );
}
