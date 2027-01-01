"use client";

// The context chip: how much of the window of the model that actually answered last this chat is using, which model that
// was, and where older turns start being summarised. Per model: a chat on Auto can be answered by several (docs/36).

import { PieChartIcon } from "lucide-react";
import { useState } from "react";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import type { ChatContext, ContextModel } from "@/lib/agent";
import { tokens } from "@/lib/format";
import type { ModelInfo } from "@/lib/providers";
import { cn } from "@/lib/utils";

const pctOf = (part: number, whole: number) => (whole > 0 ? Math.min(100, Math.round((Math.max(0, part) / whole) * 100)) : 0);

export function ContextMeter({ info, context, chip }: { info: ModelInfo | null | undefined; context: ChatContext | null | undefined; chip: string }) {
  const [open, setOpen] = useState(false);
  const models = context?.models ?? [];
  const last: ContextModel | undefined = models[0];
  if (!last && !info) return null;

  // Measured against the model that answered last; before the first reply, against the one that will answer.
  const model = last?.model ?? info?.model ?? "";
  const provider = last?.provider ?? "";
  const window = last?.context_window ?? info?.context_window ?? 0;
  const used = last?.last_prompt_tokens ?? 0;
  const cached = last?.last_cached_prompt_tokens ?? 0;
  const summaryAt = context?.summary_at ?? info?.compact_at ?? 0;
  const pct = pctOf(used, window);
  const summaryPct = pctOf(summaryAt, window);
  const warning = summaryAt > 0 && used >= summaryAt;
  const next = info && last && info.model !== last.model ? info : null; // the next reply goes to a different model

  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger
        aria-label={`Context: ${tokens(used)} of ${tokens(window)} tokens (${pct}%) on ${model}`}
        className={cn(chip, "shrink-0", warning && "text-warning-foreground")}
        title={`${model}: ${tokens(used)} of ${tokens(window)} tokens`}
      >
        <PieChartIcon className="size-3.5" />
        <span className="hidden truncate tabular-nums @sm:inline">{pct}%</span>
      </PopoverTrigger>
      <PopoverPopup align="start" className="w-80 p-3" side="top" viewportClassName="p-0">
        <p className="font-medium text-muted-foreground text-xs">Context · {last ? "last reply" : "next reply"}</p>
        <p className="mt-0.5 truncate font-medium text-sm" title={model}>
          {model || "Auto"}
          {provider ? <span className="ms-1.5 font-normal text-muted-foreground text-xs">{provider}</span> : null}
        </p>
        <p className="mt-1.5 flex items-baseline gap-1.5">
          <span className="font-heading font-semibold text-lg tabular-nums">{tokens(used)}</span>
          <span className="text-muted-foreground text-xs">of {tokens(window)} tokens</span>
          <span className={cn("ms-auto font-medium text-xs tabular-nums", warning ? "text-warning-foreground" : "text-muted-foreground")}>{pct}%</span>
        </p>
        <div aria-hidden="true" className="relative mt-1.5 h-1.5 overflow-hidden rounded-full bg-foreground/10">
          <span className={cn("block h-full rounded-full motion-control", warning ? "bg-warning" : "bg-brand")} style={{ width: `${pct}%` }} />
          {summaryAt > 0 ? <span className="absolute top-0 h-full w-px bg-foreground/40" style={{ left: `${summaryPct}%` }} title={`Auto-summary at ${tokens(summaryAt)} tokens`} /> : null}
        </div>
        <dl className="mt-2.5 flex flex-col gap-1 text-xs">
          <Row label="Free space" value={tokens(Math.max(0, window - used))} />
          {cached ? <Row label="Cached input" value={tokens(cached)} /> : null}
          {summaryAt > 0 ? <Row label="Auto-summary at (this chat)" value={tokens(summaryAt)} /> : null}
          {last ? <Row label="Peak on this model" value={tokens(last.peak_prompt_tokens)} /> : null}
        </dl>

        {next ? (
          <p className="mt-2 rounded-md border px-2 py-1.5 text-xs">
            <span className="text-muted-foreground">Next reply: </span>
            <span className="font-medium">{next.model}</span>
            <span className="text-muted-foreground"> · {tokens(next.context_window)} window, {pctOf(used, next.context_window)}% of it</span>
          </p>
        ) : null}

        {models.length > 1 ? (
          <div className="mt-2.5 border-t pt-2">
            <p className="font-medium text-muted-foreground text-xs">Models in this chat</p>
            <ul className="mt-1 flex flex-col gap-1.5">
              {models.map((m) => (
                <li className="text-xs" key={`${m.provider_id}:${m.model}`}>
                  <div className="flex items-baseline gap-1.5">
                    <span className="truncate font-medium" title={m.model}>
                      {m.model}
                    </span>
                    <span className="truncate text-muted-foreground">{m.provider}</span>
                    <span className="ms-auto shrink-0 tabular-nums">{pctOf(m.last_prompt_tokens, m.context_window)}%</span>
                  </div>
                  <div className="flex gap-2 text-[0.65rem] text-muted-foreground tabular-nums">
                    <span>
                      {tokens(m.last_prompt_tokens)} / {tokens(m.context_window)}
                    </span>
                    <span>
                      {m.calls} call{m.calls === 1 ? "" : "s"}
                    </span>
                    <span>peak {tokens(m.peak_prompt_tokens)}</span>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        <p className="mt-2 text-[0.65rem] text-muted-foreground">
          From the last model call of each model. Past the marker, older turns are summarised; the chat keeps its full history.
        </p>
      </PopoverPopup>
    </Popover>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="tabular-nums">{value}</dd>
    </div>
  );
}
