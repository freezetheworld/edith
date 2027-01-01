"use client";

// The reasoning chip: how hard this model should think before it answers. Only shown for models whose provider we know
// how to control (Z.ai's on/off thinking, OpenAI-style low/medium/high effort).

import { BrainIcon, CheckIcon } from "lucide-react";
import { useState } from "react";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import { REASONING_EFFORT, REASONING_TOGGLE, type Reasoning, reasoningLabel } from "@/lib/agent";
import type { ModelInfo } from "@/lib/providers";
import { cn } from "@/lib/utils";

export function ReasoningPicker({ value, onChange, info, chip }: { value: Reasoning; onChange: (next: Reasoning) => void; info: ModelInfo | null | undefined; chip: string }) {
  const [open, setOpen] = useState(false);
  if (!info?.reasoning) return null;
  const options = info.reasoning === "toggle" ? REASONING_TOGGLE : REASONING_EFFORT;
  const label = reasoningLabel(value);
  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger aria-label={`Reasoning: ${label}`} className={cn(chip, "shrink-0")} title={`Reasoning: ${label}`}>
        <BrainIcon className="size-3.5" />
        <span className="hidden truncate @lg:inline">{label}</span>
      </PopoverTrigger>
      <PopoverPopup align="start" className="w-72 p-1.5" side="top" viewportClassName="p-0">
        <p className="px-2 pt-1 pb-1.5 font-medium text-muted-foreground text-xs">Reasoning</p>
        <div aria-label="Reasoning" className="flex flex-col gap-0.5" role="radiogroup">
          {options.map((option) => {
            const current = option.value === value;
            return (
              <button
                aria-checked={current}
                className={cn("flex items-start gap-2.5 rounded-lg px-2 py-1.5 text-start outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", current && "bg-accent/60")}
                key={option.value || "auto"}
                onClick={() => {
                  onChange(option.value);
                  setOpen(false);
                }}
                role="radio"
                type="button"
              >
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="font-medium text-sm">{option.label}</span>
                  <span className="text-muted-foreground text-[0.7rem] leading-snug">{option.hint}</span>
                </span>
                {current && <CheckIcon className="mt-0.5 size-3.5 shrink-0 text-brand" />}
              </button>
            );
          })}
        </div>
        <p className="px-2 pt-1.5 pb-1 text-[0.65rem] text-muted-foreground">Changes how hard {info.model || "the model"} thinks, not what it knows.</p>
      </PopoverPopup>
    </Popover>
  );
}
