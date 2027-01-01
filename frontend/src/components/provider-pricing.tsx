"use client";

import { ClockIcon } from "lucide-react";
import { formatPrice, type ModelPrice, type PricingNow } from "@/lib/providers";
import { cn } from "@/lib/utils";

/** "Thu 01:00", or "01:00" when it is today. In the viewer's own time zone. */
function when(iso: string): string {
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return today ? time : `${d.toLocaleDateString([], { weekday: "short" })} ${time}`;
}

/** A small pill: peak (dearer) or off-peak (cheaper) right now, for providers whose price depends on the hour. */
export function PeakBadge({ pricing, className, model, compact }: { pricing?: PricingNow; className?: string; model?: string; compact?: boolean }) {
  if (!pricing?.scheduled) return null;
  // A schedule for some models only (OpenCode Go's DeepSeek) says nothing about the others.
  const scoped = pricing.applies_to?.length ? (model ? pricing.applies_to.includes(model) : pricing.default_affected !== false) : true;
  if (!scoped) return null;
  const peak = pricing.peak;
  return (
    <span
      className={cn("inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-px font-medium text-[10px]", peak ? "bg-warning/15 text-warning-foreground" : "bg-success/12 text-success-foreground", className)}
      title={`${peak ? "Peak price" : "Off-peak price"} now${pricing.until ? `, until ${when(pricing.until)}` : ""}. ${pricing.summary}`}
    >
      <ClockIcon className="size-3" />
      {compact ? <span className="sr-only">{peak ? "Peak" : "Off-peak"}</span> : peak ? "Peak" : "Off-peak"}
    </span>
  );
}

/** One line: what the price is doing now and until when, then the hours in plain words. */
export function PricingLine({ pricing, className }: { pricing?: PricingNow; className?: string }) {
  if (!pricing?.scheduled) return null;
  const factor = pricing.off_peak_factor ?? 1;
  const what = pricing.charges === "quota" ? "of the plan's credits" : "of the peak price";
  const now = pricing.peak ? (pricing.charges === "quota" ? "Peak now: full credit rate" : "Peak price now") : factor < 1 ? `Off-peak now: ${Math.round(factor * 100)}% ${what}` : "Off-peak now";
  return (
    <p className={cn("flex items-start gap-1.5 text-muted-foreground text-xs", className)}>
      <ClockIcon className={cn("mt-px size-3.5 shrink-0", pricing.peak ? "text-warning-foreground" : "text-success-foreground")} />
      <span className="min-w-0">
        <span className={cn("font-medium", pricing.peak ? "text-warning-foreground" : "text-success-foreground")}>{now}</span>
        {pricing.until && <>, until {when(pricing.until)}</>}. {pricing.summary}
      </span>
    </p>
  );
}

/** The price list `/providers/models` returns next to each provider's models. */
export type ListedPrices = { prices?: Record<string, ModelPrice>; estimates?: Record<string, string> };

/** "$0.15 in · $0.60 out" for this model at this hour; "~$…" when it is an estimate from the price book. */
export function modelPriceNow(pricing: PricingNow | undefined, model: string, listed?: ListedPrices): string {
  const price = pricing?.models?.[model] ?? listed?.prices?.[model];
  const estimate = Boolean(pricing?.models?.[model] ? pricing?.estimates?.[model] : listed?.estimates?.[model]);
  return formatPrice(price, estimate);
}

/** Where an estimated price came from, for a tooltip; empty for the provider's own price. */
export function modelPriceSource(pricing: PricingNow | undefined, model: string, listed?: ListedPrices): string {
  return pricing?.estimates?.[model] ?? listed?.estimates?.[model] ?? "";
}
