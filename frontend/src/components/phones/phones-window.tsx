"use client";

// The rail's phone item and the Phones window it opens: which iPhones are paired, adding one, and revoking one.
// The window and the CLI (python -m app.features.mobile.cli) go through the same /phones routes, so a code made
// from either cancels any earlier unused one — and closing the pairing view cancels its code too.

import { PlusIcon, SmartphoneIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { StatusDot } from "@/components/kit";
import { CopyButton } from "@/components/rich/copy-button";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogPanel,
  DialogPopup,
  DialogTitle,
} from "@/components/ui/dialog";
import { toastManager } from "@/components/ui/toast";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { useApi } from "@/hooks/use-api";
import { usePluginOn } from "@/hooks/use-plugin-on";
import { useNow } from "@/hooks/use-now";
import { api } from "@/lib/api";
import { dateFormat, formatCountdown, timeAgo } from "@/lib/format";
import { cn } from "@/lib/utils";

type PhoneDevice = {
  id: string;
  name: string;
  created_at: string | null;
  last_seen_at: string | null;
  revoked_at: string | null;
  online: boolean;
  push: boolean;
};

type PhonesData = {
  devices: PhoneDevice[];
  revoked: PhoneDevice[];
  url: string;
  pairing_expires_at: string | null;
};

type Pairing = { code: string; url: string; expires_at: string; ttl_s: number; qr_svg: string };

const DAY = dateFormat({ day: "numeric", month: "short", year: "numeric" });

/* ---------- the window ---------- */

function DeviceRow({ device, onRevoke, revoking }: { device: PhoneDevice; onRevoke: () => void; revoking: boolean }) {
  return (
    <div className="anim-rise flex items-center gap-3 rounded-xl border bg-background/40 px-3 py-2.5">
      <StatusDot className="size-2" live={device.online} tone={device.online ? "success" : "neutral"} />
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate font-medium text-sm">{device.name}</span>
          {device.push && (
            <span className="shrink-0 rounded-full bg-accent px-1.5 text-muted-foreground text-[10px]" title="Notifications reach this phone even when the app is closed">
              Push
            </span>
          )}
        </div>
        <div className="truncate text-muted-foreground text-xs">
          added {device.created_at ? DAY.format(new Date(device.created_at)) : "—"} · last seen {timeAgo(device.last_seen_at)}
        </div>
      </div>
      <Button disabled={revoking} onClick={onRevoke} size="xs" variant="ghost">
        {revoking ? "Revoking…" : "Revoke"}
      </Button>
    </div>
  );
}

function PhonesWindow({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [pairing, setPairing] = useState<Pairing | null>(null);
  // While a code is showing, poll fast enough to notice the moment the phone redeems it.
  const q = useApi<PhonesData>(open ? "/phones" : null, { pollMs: pairing ? 5_000 : 30_000 });
  const [adding, setAdding] = useState(false);
  const [revoking, setRevoking] = useState<string | null>(null);
  const known = useRef(-1);

  useEffect(() => {
    const count = q.data?.devices.length ?? -1;
    // The list grew while a code was on screen: the phone paired, the QR has done its job.
    if (pairing && known.current >= 0 && count > known.current) {
      setPairing(null);
      const phone = q.data?.devices[0];
      toastManager.add({ title: `${phone?.name ?? "iPhone"} paired`, type: "success" });
    }
    known.current = count;
  }, [q.data, pairing]);

  const makeCode = async () => {
    setAdding(true);
    try {
      const fresh = await api<Pairing>("/phones/pairing", { method: "POST" });
      known.current = q.data?.devices.length ?? known.current; // the next device that appears is this code being used
      setPairing(fresh);
    } catch (failure) {
      toastManager.add({
        title: "Could not make a pairing code",
        description: failure instanceof Error ? failure.message : String(failure),
        type: "error",
      });
    } finally {
      setAdding(false);
    }
  };

  const cancelCode = () => {
    setPairing(null);
    void api("/phones/pairing", { method: "DELETE" }).catch(() => undefined); // the code dies with the view
    void q.reload();
  };

  // Closing the whole window takes the QR view with it, so its code is cancelled the same way.
  const close = () => {
    onClose();
    if (pairing) cancelCode();
  };

  const revoke = async (device: PhoneDevice) => {
    setRevoking(device.id);
    try {
      q.setData(await api<PhonesData>(`/phones/${device.id}/revoke`, { method: "POST" }));
      toastManager.add({ title: `${device.name} unpaired`, description: "It will need a new code to come back.", type: "success" });
    } catch (failure) {
      toastManager.add({
        title: "Could not unpair",
        description: failure instanceof Error ? failure.message : String(failure),
        type: "error",
      });
    } finally {
      setRevoking(null);
    }
  };

  const devices = q.data?.devices ?? [];
  const revoked = q.data?.revoked ?? [];

  return (
    <Dialog onOpenChange={(value) => !value && close()} open={open}>
      <DialogPopup className="w-[min(96vw,30rem)]">
        <DialogHeader>
          <div className="flex items-center gap-3 pe-8">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-brand-soft text-brand">
              <SmartphoneIcon className="size-5" strokeWidth={1.6} />
            </span>
            <div className="min-w-0">
              <DialogTitle className="text-lg">Phones</DialogTitle>
              <DialogDescription className="text-xs">iPhones paired with Sanctuary through the EDITH app.</DialogDescription>
            </div>
          </div>
        </DialogHeader>
        <DialogPanel className="min-h-40">
          {q.loading && <div className="py-10 text-center text-muted-foreground text-sm">Loading…</div>}
          {q.error && <div className="py-6 text-center text-muted-foreground text-sm">Could not load: {q.error}</div>}
          {q.data && (
            <div className="grid gap-2">
              {devices.length === 0 ? (
                <div className="rounded-xl border border-dashed px-4 py-8 text-center text-muted-foreground text-sm">
                  No iPhones are paired yet. Add one and scan the QR with the EDITH app.
                </div>
              ) : (
                devices.map((device) => <DeviceRow device={device} key={device.id} onRevoke={() => void revoke(device)} revoking={revoking === device.id} />)
              )}
              {revoked.length > 0 && (
                <div className="grid gap-1 pt-1">
                  {revoked.map((device) => (
                    <div className="flex items-center gap-2 px-3 text-muted-foreground text-xs" key={device.id} title={device.id}>
                      <span className="truncate line-through decoration-muted-foreground/50">{device.name}</span>
                      <span className="shrink-0">revoked {device.revoked_at ? DAY.format(new Date(device.revoked_at)) : "—"}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </DialogPanel>
        <DialogFooter>
          <Button loading={adding} onClick={() => void makeCode()}>
            <PlusIcon />
            Add device
          </Button>
        </DialogFooter>
      </DialogPopup>

      <PairingDialog onCancel={cancelCode} onNewCode={() => void makeCode()} pairing={pairing} />
    </Dialog>
  );
}

/* ---------- the QR + code view ---------- */

function PairingDialog({ pairing, onCancel, onNewCode }: { pairing: Pairing | null; onCancel: () => void; onNewCode: () => void }) {
  const now = useNow(Boolean(pairing));
  const left = pairing ? Date.parse(pairing.expires_at) - now : 0;
  const expired = Boolean(pairing) && left <= 0;
  return (
    <Dialog onOpenChange={(open) => !open && onCancel()} open={Boolean(pairing)}>
      {pairing && (
        <DialogPopup className="w-[min(96vw,26rem)]">
          <DialogHeader>
            <DialogTitle className="text-lg">Add a phone</DialogTitle>
            <DialogDescription className="text-xs">
              Scan the QR with the EDITH app, or type the code into it. One code, one phone, single use.
            </DialogDescription>
          </DialogHeader>
          <DialogPanel>
            <div className="grid justify-items-center gap-4">
              <div
                className={cn("rounded-xl border bg-white p-3 [&_svg]:size-44 sm:[&_svg]:size-48", expired && "opacity-40 grayscale")}
                // The QR is drawn by our own backend (segno): nothing here ever leaves this server.
                dangerouslySetInnerHTML={{ __html: pairing.qr_svg }}
              />
              <div className="grid w-full justify-items-center gap-1">
                <div className="font-mono text-center text-lg font-semibold tracking-[0.12em] break-all sm:text-xl">{pairing.code}</div>
                <div className={cn("text-muted-foreground text-xs tabular-nums", expired && "text-warning-foreground")}>
                  {expired ? "This code has expired." : `Valid for ${formatCountdown(left)} — then make a new one.`}
                </div>
              </div>
              <CopyButton label="Copy code" text={pairing.code} />
            </div>
          </DialogPanel>
          <DialogFooter>
            {expired ? (
              <Button onClick={onNewCode}>Make a new code</Button>
            ) : (
              <Button onClick={onCancel} variant="ghost">
                Cancel
              </Button>
            )}
          </DialogFooter>
        </DialogPopup>
      )}
    </Dialog>
  );
}

/* ---------- the rail item ---------- */

/** The phone item in the far-left rail: opens the Phones window over whatever page you are on. */
export function PhonesButton() {
  return usePluginOn("mobile") ? <PhonesRailButton /> : null;
}

function PhonesRailButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={
            <button
              aria-label="Phones"
              className="relative flex size-9 items-center justify-center rounded-lg text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => setOpen(true)}
              type="button"
            />
          }
        >
          <SmartphoneIcon className="size-4" strokeWidth={1.6} />
        </TooltipTrigger>
        <TooltipPopup side="right" sideOffset={10}>
          <span className="flex max-w-56 flex-col gap-0.5 text-start">
            <span className="font-medium">Phones</span>
            <span className="text-xs opacity-80">iPhones paired with Sanctuary, and pairing a new one</span>
          </span>
        </TooltipPopup>
      </Tooltip>
      <PhonesWindow onClose={() => setOpen(false)} open={open} />
    </>
  );
}
