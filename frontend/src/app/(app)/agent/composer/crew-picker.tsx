"use client";

// The crew chip: its popup lists four named sizes (Pair, Squad, Crew, Swarm). Choosing one applies it to this chat
// at once; the backend caps delegate at that number.

import { CheckIcon, UsersIcon } from "lucide-react";
import { useState } from "react";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import { CREW_MODES, type CrewSize, crewMode } from "@/lib/agent";
import { cn } from "@/lib/utils";

export function CrewPicker({ value, onChange, chip }: { value: CrewSize; onChange: (next: CrewSize) => void; chip: string }) {
  const [open, setOpen] = useState(false);
  const mode = crewMode(value);
  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger
        aria-label={`Crew size: ${mode.name}, ${mode.value} agents`}
        className={cn(chip, "shrink-0")}
        title={`${mode.name}: up to ${mode.value} agents at once`}
      >
        <UsersIcon className="size-3.5" />
        <span className="hidden truncate @lg:inline">{mode.name}</span>
      </PopoverTrigger>
      <PopoverPopup align="start" className="w-72 p-1.5" side="top" viewportClassName="p-0">
        <p className="px-2 pt-1 pb-1.5 font-medium text-muted-foreground text-xs">Crew size</p>
        <div aria-label="Crew size" className="flex flex-col gap-0.5" role="radiogroup">
          {CREW_MODES.map((option) => {
            const current = option.value === value;
            return (
              <button
                aria-checked={current}
                className={cn("flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-start outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", current && "bg-accent/60")}
                key={option.value}
                onClick={() => {
                  onChange(option.value);
                  setOpen(false);
                }}
                role="radio"
                type="button"
              >
                <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-md border font-medium text-xs tabular-nums", current ? "border-brand/40 bg-background text-brand" : "bg-muted/50 text-muted-foreground")}>
                  {option.value}
                </span>
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="flex items-baseline gap-1.5">
                    <span className="font-medium text-sm">{option.name}</span>
                    <span className="text-muted-foreground text-[0.65rem]">{option.value} agents</span>
                  </span>
                  <span className="text-muted-foreground text-[0.7rem] leading-snug">{option.hint}</span>
                </span>
                {current && <CheckIcon className="size-3.5 shrink-0 text-brand" />}
              </button>
            );
          })}
        </div>
        <p className="px-2 pt-1.5 pb-1 text-[0.65rem] text-muted-foreground">How many agents one request may start at once.</p>
      </PopoverPopup>
    </Popover>
  );
}
