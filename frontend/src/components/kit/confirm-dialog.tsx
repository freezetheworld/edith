"use client";

import { useState } from "react";
import { AlertDialog, AlertDialogClose, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogPopup, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fail } from "@/components/studio-ui";

export type ConfirmFact = { label: string; value: React.ReactNode };

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  facts,
  children,
  confirmLabel,
  cancelLabel = "Cancel",
  destructive,
  typeToConfirm,
  confirmDisabled,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: React.ReactNode;
  facts?: ConfirmFact[];
  children?: React.ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  destructive?: boolean;
  typeToConfirm?: string;
  confirmDisabled?: boolean;
  onConfirm: () => void | Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [typed, setTyped] = useState("");
  const locked = typeToConfirm !== undefined && typed.trim() !== typeToConfirm;

  function change(next: boolean) {
    if (busy) return;
    if (!next) setTyped("");
    onOpenChange(next);
  }

  async function confirm() {
    setBusy(true);
    try {
      await onConfirm();
      setTyped("");
      onOpenChange(false);
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AlertDialog onOpenChange={change} open={open}>
      <AlertDialogPopup>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          {description && <AlertDialogDescription>{description}</AlertDialogDescription>}
        </AlertDialogHeader>
        {(facts?.length || children || typeToConfirm !== undefined) && (
          <div className="flex flex-col gap-4 px-6 pb-5">
            {facts && facts.length > 0 && (
              <dl className="flex flex-col divide-y rounded-lg border text-sm">
                {facts.map((fact) => (
                  <div className="flex items-baseline justify-between gap-6 px-3 py-2" key={fact.label}>
                    <dt className="shrink-0 text-muted-foreground">{fact.label}</dt>
                    <dd className="min-w-0 break-words text-end font-medium">{fact.value}</dd>
                  </div>
                ))}
              </dl>
            )}
            {children}
            {typeToConfirm !== undefined && (
              <label className="flex flex-col gap-1.5 text-sm">
                <span className="text-muted-foreground">
                  Type <span className="font-medium text-foreground">{typeToConfirm}</span> to confirm.
                </span>
                <Input autoComplete="off" onChange={(event) => setTyped(event.target.value)} value={typed} />
              </label>
            )}
          </div>
        )}
        <AlertDialogFooter>
          <AlertDialogClose disabled={busy} render={<Button variant="ghost" />}>
            {cancelLabel}
          </AlertDialogClose>
          <Button disabled={locked || confirmDisabled} loading={busy} onClick={() => void confirm()} variant={destructive ? "destructive" : "default"}>
            {confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogPopup>
    </AlertDialog>
  );
}
