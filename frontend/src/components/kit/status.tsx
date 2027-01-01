"use client";

import { Badge } from "@/components/ui/badge";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { TONE_BADGE, TONE_DOT, type Tone } from "@/lib/status";
import { cn } from "@/lib/utils";

export function StatusDot({ tone, live, className }: { tone: Tone; live?: boolean; className?: string }) {
  return (
    <span aria-hidden="true" className={cn("relative inline-flex size-1.5 shrink-0 rounded-full", TONE_DOT[tone], className)}>
      {live && <span className={cn("live-ping absolute inset-0 rounded-full", TONE_DOT[tone])} />}
    </span>
  );
}

export function StatusBadge({ tone, label, hint, dot = true, live, size, className }: { tone: Tone; label: string; hint?: string; dot?: boolean; live?: boolean; size?: "sm" | "default" | "lg"; className?: string }) {
  const badge = (
    <Badge className={cn("gap-1.5", className)} size={size} variant={TONE_BADGE[tone]}>
      {dot && <StatusDot live={live} tone={tone} />}
      {label}
    </Badge>
  );
  if (!hint) return badge;
  return (
    <Tooltip>
      <TooltipTrigger render={<button className="inline-flex cursor-default rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring" type="button" />}>{badge}</TooltipTrigger>
      <TooltipPopup>{hint}</TooltipPopup>
    </Tooltip>
  );
}
