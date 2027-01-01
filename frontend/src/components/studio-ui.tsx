"use client";

import Link from "next/link";
import { Icon } from "@/components/icon";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Select, SelectItem, SelectPopup, SelectTrigger, SelectValue } from "@/components/ui/select";
import { toastManager } from "@/components/ui/toast";
import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  actions,
  back,
  count,
  meta,
  tabs,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  back?: { href: string; label: string };
  count?: number | null;
  meta?: React.ReactNode;
  tabs?: React.ReactNode;
}) {
  return (
    <header className={cn("flex flex-col gap-3", tabs && "border-b")}>
      {back && (
        <Link className="-mb-1 flex w-fit items-center gap-1.5 rounded-sm text-muted-foreground text-xs outline-none motion-control hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" href={back.href}>
          <Icon name="arrowLeft" size={12} />
          {back.label}
        </Link>
      )}
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
            <h1 className="min-w-0 break-words font-heading font-semibold text-2xl tracking-tight">{title}</h1>
            {count != null && <span className="rounded-md bg-muted px-1.5 py-0.5 font-medium text-muted-foreground text-xs tabular-nums">{count}</span>}
            {meta}
          </div>
          {description && <p className="max-w-2xl text-muted-foreground text-sm">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {tabs}
    </header>
  );
}

export function PageShell({
  children,
  wide,
  full,
  fill,
  className,
}: {
  children: React.ReactNode;
  wide?: boolean;
  full?: boolean;
  fill?: boolean;
  className?: string;
}) {
  return (
    <div
      data-motion="page"
      className={cn(
        "mx-auto flex w-full flex-col gap-5 px-4 py-6 sm:px-6",
        full || fill ? "max-w-none" : wide ? "max-w-screen-2xl" : "max-w-7xl",
        fill && "h-[calc(100dvh-3rem)] min-h-0 overflow-hidden",
        className,
      )}
    >
      {children}
    </div>
  );
}

export function LoadError({ title, message, onRetry }: { title: string; message: string | null; onRetry?: () => void }) {
  if (!message) return null;
  return (
    <Alert variant="error">
      <Icon name="infoCircle" />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>
        {message}
        {onRetry && (
          <button className="ms-2 cursor-pointer rounded-sm font-medium underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={onRetry} type="button">
            Try again
          </button>
        )}
      </AlertDescription>
    </Alert>
  );
}

export type Option<T extends string> = {
  value: T;
  label: string;
  disabled?: boolean;
  icon?: React.ReactNode;
};

export function ChoiceSelect<T extends string>({
  value,
  onValueChange,
  options,
  placeholder = "Choose…",
  className,
  disabled,
  required,
  size,
  ...aria
}: {
  value: T | null;
  onValueChange: (value: T) => void;
  options: readonly Option<T>[];
  placeholder?: string;
  className?: string;
  disabled?: boolean;
  required?: boolean;
  size?: "sm" | "default";
  "aria-label"?: string;
  id?: string;
}) {
  return (
    <Select
      disabled={disabled}
      items={options}
      onValueChange={(next) => next !== null && onValueChange(next as T)}
      required={required}
      value={value}
    >
      <SelectTrigger className={cn("min-w-0", className)} size={size} {...aria}>
        {options.find((option) => option.value === value)?.icon}
        <SelectValue className="min-w-0 flex-1 truncate text-start" placeholder={placeholder} />
      </SelectTrigger>
      <SelectPopup alignItemWithTrigger={false} className="max-h-72">
        {options.map((option) => (
          <SelectItem disabled={option.disabled} key={option.value} value={option.value}>
            {option.icon ? (
              <span className="flex min-w-0 items-center gap-2">
                {option.icon}
                <span className="truncate">{option.label}</span>
              </span>
            ) : (
              option.label
            )}
          </SelectItem>
        ))}
      </SelectPopup>
    </Select>
  );
}

export function notify(title: string, description?: string) {
  toastManager.add({ title, description, type: "success" });
}

export function fail(error: unknown, title = "Something went wrong") {
  toastManager.add({ title, description: error instanceof Error ? error.message : String(error), type: "error" });
}
