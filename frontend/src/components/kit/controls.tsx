"use client";

import { useRef } from "react";
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Icon, type IconName } from "@/components/icon";
import { cn } from "@/lib/utils";

export type Segment<T extends string> = { value: T; label: string; icon?: IconName; disabled?: boolean };

export function SegmentedControl<T extends string>({
  value,
  onValueChange,
  options,
  size = "default",
  iconOnly,
  className,
  "aria-label": ariaLabel,
}: {
  value: T;
  onValueChange: (value: T) => void;
  options: readonly Segment<T>[];
  size?: "sm" | "default";
  iconOnly?: boolean;
  className?: string;
  "aria-label": string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const enabled = options.map((option, index) => (option.disabled ? -1 : index)).filter((index) => index >= 0);
  return (
    <div aria-label={ariaLabel} className={cn("inline-flex w-fit items-center gap-0.5 rounded-lg bg-muted p-0.5", className)} role="radiogroup">
      {options.map((option, index) => {
        const selected = option.value === value;
        return (
          <button
            aria-checked={selected}
            aria-label={iconOnly ? option.label : undefined}
            className={cn(
              "inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-md font-medium outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50",
              size === "sm" ? "h-6 px-2 text-xs" : "h-7 px-2.5 text-sm",
              selected ? "bg-background text-foreground shadow-xs/5" : "text-muted-foreground hover:text-foreground",
            )}
            disabled={option.disabled}
            key={option.value}
            onClick={() => onValueChange(option.value)}
            onKeyDown={(event) => {
              const at = enabled.indexOf(index);
              let next: number | undefined;
              if (event.key === "ArrowRight" || event.key === "ArrowDown") next = enabled[(at + 1) % enabled.length];
              else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = enabled[(at + enabled.length - 1) % enabled.length];
              else if (event.key === "Home") next = enabled[0];
              else if (event.key === "End") next = enabled[enabled.length - 1];
              if (next === undefined) return;
              event.preventDefault();
              onValueChange(options[next]!.value);
              refs.current[next]?.focus();
            }}
            ref={(element) => {
              refs.current[index] = element;
            }}
            role="radio"
            tabIndex={selected ? 0 : -1}
            title={iconOnly ? option.label : undefined}
            type="button"
          >
            {option.icon && <Icon name={option.icon} size={size === "sm" ? 12 : 14} />}
            {!iconOnly && option.label}
          </button>
        );
      })}
    </div>
  );
}

export function EmptyState({ icon, title, description, action, bordered = true, className }: { icon?: IconName; title: string; description?: React.ReactNode; action?: React.ReactNode; bordered?: boolean; className?: string }) {
  return (
    <Empty className={cn("py-12", bordered && "rounded-xl border", className)}>
      <EmptyHeader>
        {icon && (
          <EmptyMedia>
            <Icon className="text-muted-foreground" name={icon} size={20} />
          </EmptyMedia>
        )}
        <EmptyTitle className="text-base sm:text-sm">{title}</EmptyTitle>
        {description && <EmptyDescription>{description}</EmptyDescription>}
      </EmptyHeader>
      {action && <EmptyContent>{action}</EmptyContent>}
    </Empty>
  );
}
