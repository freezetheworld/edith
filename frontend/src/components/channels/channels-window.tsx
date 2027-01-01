"use client";

// The rail's Channels item and the Manage channels window it opens: link WhatsApp by QR, see its status, the allowed
// senders and how many unknown numbers were ignored, and unlink. Built the same way as Phones
// (components/phones/phones-window.tsx): the same Dialog parts, the same tight bordered look, no new colours or fonts.

import { MessagesSquareIcon, PlusIcon, XIcon } from "lucide-react";
import { createContext, useContext, useEffect, useState } from "react";
import { StatusDot } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { Dialog, DialogDescription, DialogHeader, DialogPanel, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { toastManager } from "@/components/ui/toast";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { useApi } from "@/hooks/use-api";
import { usePluginOn } from "@/hooks/use-plugin-on";
import { useNow } from "@/hooks/use-now";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import type { Tone } from "@/lib/status";
import { cn } from "@/lib/utils";

type Sender = { address: string; label: string; role: string };
type Channel = {
  kind: string;
  status: "unlinked" | "qr" | "connecting" | "open" | "logged_out" | "error";
  number: string;
  linked_at: string | null;
  enabled: boolean;
  senders: Sender[];
  ignored: number;
  last_ignored?: string;
  last_ignored_name?: string;
  last_in: string | null;
  last_out: string | null;
};
type ChannelsData = { channels: Channel[]; kinds: { kind: string; available: boolean }[] };
type LinkResult = { qr_base64: string | null; expires_at: string | null };

const STATUS_LABEL: Record<Channel["status"], string> = {
  unlinked: "Not linked",
  qr: "Waiting to link",
  connecting: "Connecting",
  open: "Linked",
  logged_out: "WhatsApp unlinked this device. Link again.",
  error: "Error",
};

function dotTone(status?: Channel["status"]): Tone {
  if (status === "open") return "success";
  if (status === "qr" || status === "logged_out" || status === "error") return "warning";
  return "neutral";
}

/* ---------- the shared open state (like useMonitor) ---------- */

type Value = { open: () => void };
const Context = createContext<Value | null>(null);

export function useChannels(): Value {
  const value = useContext(Context);
  if (!value) throw new Error("useChannels needs <ChannelsProvider>");
  return value;
}

export function ChannelsProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <Context.Provider value={{ open: () => setOpen(true) }}>
      {children}
      <ChannelsWindow onClose={() => setOpen(false)} open={open} />
    </Context.Provider>
  );
}

/* ---------- the window ---------- */

function ChannelsWindow({ open, onClose }: { open: boolean; onClose: () => void }) {
  const q = useApi<ChannelsData>(open ? "/channels" : null, { pollMs: 10_000 });
  const [linking, setLinking] = useState(false);
  const [qr, setQr] = useState<LinkResult | null>(null);
  const [adding, setAdding] = useState(false);
  const [number, setNumber] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);

  const channels = q.data?.channels ?? [];
  const whatsapp = channels.find((c) => c.kind === "whatsapp");
  const future = q.data?.kinds ?? [];

  // While the QR shows: WhatsApp rotates it about every 20 s, so fetch the current one every 3 s, and watch the status
  // so the view closes by itself the moment the phone links (docs/53 §4.3).
  const showingQr = Boolean(qr);
  const setData = q.setData;
  useEffect(() => {
    if (!showingQr) return;
    const timer = setInterval(() => {
      api<LinkResult>("/channels/whatsapp/qr")
        .then((next) => next.qr_base64 && setQr((current) => (current ? next : current)))
        .catch(() => {});
      api<ChannelsData>("/channels")
        .then((next) => {
          setData(next);
          if (next.channels.find((c) => c.kind === "whatsapp")?.status === "open") {
            setQr(null);
            toastManager.add({ title: "WhatsApp linked", description: "Add your number to Allowed senders, then message EDITH.", type: "success" });
          }
        })
        .catch(() => {});
    }, 3_000);
    return () => clearInterval(timer);
  }, [showingQr, setData]);

  const run = async (action: () => Promise<ChannelsData>) => {
    if (busy) return;
    setBusy(true);
    try {
      q.setData(await action());
    } catch (failure) {
      toastManager.add({
        title: "Could not save",
        description: failure instanceof Error ? failure.message : String(failure),
        type: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  const link = async () => {
    setLinking(true);
    try {
      const result = await api<LinkResult>("/channels/whatsapp/link", { method: "POST" });
      setQr(result);
    } catch (failure) {
      toastManager.add({
        title: "Could not start linking",
        description: failure instanceof Error ? failure.message : String(failure),
        type: "error",
      });
    } finally {
      setLinking(false);
    }
  };

  const unlink = () =>
    run(() => api<ChannelsData>("/channels/whatsapp/unlink", { method: "POST" }));

  const test = () =>
    void api("/channels/whatsapp/test", { method: "POST" })
      .then(() => toastManager.add({ title: "Test sent", type: "success" }))
      .catch((failure) => toastManager.add({ title: "Could not send a test", description: String(failure), type: "error" }));

  const toggle = () =>
    run(() => api<ChannelsData>("/channels/whatsapp", { method: "PATCH", body: { enabled: !whatsapp?.enabled } }));

  const saveSenders = (senders: Sender[]) =>
    run(() =>
      api<ChannelsData>("/channels/whatsapp/senders", {
        method: "PUT",
        body: senders.map((s) => ({ number: s.address, label: s.label })),
      })
    );

  const addNumber = () => {
    const digits = number.replace(/\D/g, "");
    if (!digits) return;
    const next = [...(whatsapp?.senders ?? []), { address: digits, label: label.trim(), role: "owner" }];
    setNumber("");
    setLabel("");
    setAdding(false);
    void saveSenders(next);
  };

  const remove = (address: string) =>
    saveSenders((whatsapp?.senders ?? []).filter((s) => s.address !== address));

  const close = () => {
    onClose();
    setQr(null); // closing the window cancels the link attempt, as Phones does
  };

  return (
    <Dialog onOpenChange={(value) => !value && close()} open={open}>
      <DialogPopup className="w-[min(96vw,32rem)]">
        <DialogHeader>
          <div className="flex items-center gap-3 pe-8">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-brand-soft text-brand">
              <MessagesSquareIcon className="size-5" strokeWidth={1.6} />
            </span>
            <div className="min-w-0">
              <DialogTitle className="text-lg">Channels</DialogTitle>
              <DialogDescription className="text-xs">Talk to EDITH from outside Sanctuary.</DialogDescription>
            </div>
          </div>
        </DialogHeader>
        <DialogPanel className="min-h-40">
          {q.loading && <div className="py-10 text-center text-muted-foreground text-sm">Loading…</div>}
          {q.error && <div className="py-6 text-center text-muted-foreground text-sm">Could not load: {q.error}</div>}
          {q.data && (
            <div className="grid gap-2">
              <div className="rounded-xl border bg-background/40">
                <div className="flex items-center gap-3 px-3 py-2.5">
                  <StatusDot live={whatsapp?.status === "connecting"} tone={dotTone(whatsapp?.status)} />
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="font-medium text-sm">WhatsApp</span>
                      {whatsapp?.number && <span className="truncate text-muted-foreground text-xs">{whatsapp.number}</span>}
                    </div>
                    <div className="truncate text-muted-foreground text-xs">
                      {STATUS_LABEL[whatsapp?.status ?? "unlinked"]}
                      {whatsapp?.status === "open" && whatsapp.linked_at ? ` · linked ${timeAgo(whatsapp.linked_at)}` : ""}
                    </div>
                  </div>
                </div>

                {whatsapp && whatsapp.status === "unlinked" ? (
                  <div className="px-3 pb-3">
                    <Button loading={linking} onClick={() => void link()}>
                      <PlusIcon />
                      Link WhatsApp
                    </Button>
                  </div>
                ) : whatsapp ? (
                  <div className="grid gap-2 border-t px-3 py-3">
                    <div className="text-muted-foreground text-xs">
                      Allowed senders <span className="opacity-70">(only these reach EDITH)</span>
                    </div>
                    {whatsapp.senders.map((s) => (
                      <div className="flex items-center gap-2" key={s.address}>
                        <span className="min-w-0 flex-1 truncate text-sm">
                          {s.label && <span className="font-medium">{s.label} </span>}
                          <span className="text-muted-foreground">+{s.address}</span>
                          {s.role === "owner" && <span className="ms-1 text-muted-foreground text-xs">(owner)</span>}
                        </span>
                        <Button aria-label={`Remove ${s.label || s.address}`} disabled={busy} onClick={() => remove(s.address)} size="xs" variant="ghost">
                          <XIcon />
                        </Button>
                      </div>
                    ))}
                    {adding ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          aria-label="Phone number"
                          autoFocus
                          className="h-8 w-32 rounded-lg border bg-background px-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                          onChange={(e) => setNumber(e.target.value)}
                          onKeyDown={(e) => e.key === "Enter" && addNumber()}
                          placeholder="+212 6…"
                          value={number}
                        />
                        <input
                          aria-label="Name"
                          className="h-8 min-w-24 flex-1 rounded-lg border bg-background px-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                          onChange={(e) => setLabel(e.target.value)}
                          onKeyDown={(e) => e.key === "Enter" && addNumber()}
                          placeholder="Name"
                          value={label}
                        />
                        <Button disabled={busy} onClick={addNumber} size="sm">Add</Button>
                      </div>
                    ) : (
                      <Button disabled={busy} onClick={() => setAdding(true)} size="sm" variant="ghost">
                        <PlusIcon /> Add number
                      </Button>
                    )}
                    {whatsapp.ignored > 0 && (
                      <div className="flex flex-col gap-1.5 text-muted-foreground text-xs">
                        <span>{whatsapp.ignored} message{whatsapp.ignored === 1 ? "" : "s"} ignored from unknown numbers</span>
                        {whatsapp.last_ignored && (
                          // WhatsApp may hide a number behind a LID (…@lid): allowing the sender as seen is the reliable way in.
                          <span className="flex items-center gap-2 rounded-lg border px-2 py-1.5">
                            <span className="min-w-0 flex-1 truncate">
                              Last: <span className="text-foreground">{whatsapp.last_ignored_name || "unknown"}</span> · {whatsapp.last_ignored}
                            </span>
                            <Button disabled={busy} onClick={() => run(() => api<ChannelsData>("/channels/whatsapp/senders/allow-last", { method: "POST" }))} size="xs" variant="outline">
                              Allow
                            </Button>
                          </span>
                        )}
                      </div>
                    )}
                    {(whatsapp.last_in || whatsapp.last_out) && (
                      <div className="text-muted-foreground text-xs">
                        {whatsapp.last_in ? `Last in ${timeAgo(whatsapp.last_in)}` : ""}
                        {whatsapp.last_in && whatsapp.last_out ? " · " : ""}
                        {whatsapp.last_out ? `last out ${timeAgo(whatsapp.last_out)}` : ""}
                      </div>
                    )}
                    <div className="flex flex-wrap gap-2">
                      <Button disabled={busy || whatsapp.senders.length === 0} onClick={test} size="sm" variant="outline">
                        Send test
                      </Button>
                      <Button disabled={busy} onClick={toggle} size="sm" variant="outline">
                        {whatsapp.enabled ? "Pause" : "Resume"}
                      </Button>
                      <Button className="ms-auto" disabled={busy} onClick={unlink} size="sm" variant="ghost">
                        Unlink
                      </Button>
                    </div>
                  </div>
                ) : null}
              </div>

              {future.map((k) => (
                <div className="flex items-center gap-3 rounded-xl border bg-background/40 px-3 py-2.5" key={k.kind}>
                  <StatusDot tone="neutral" />
                  <span className="flex-1 text-sm capitalize">{k.kind}</span>
                  <span className="text-muted-foreground text-xs">Soon</span>
                </div>
              ))}
            </div>
          )}
        </DialogPanel>
      </DialogPopup>

      <QrView onCancel={() => setQr(null)} qr={qr} />
    </Dialog>
  );
}

/* ---------- the QR view ---------- */

function QrView({ qr, onCancel }: { qr: LinkResult | null; onCancel: () => void }) {
  const now = useNow(Boolean(qr));
  const left = qr?.expires_at ? Date.parse(qr.expires_at) - now : 0;
  const expired = Boolean(qr?.expires_at) && left <= 0;
  return (
    <Dialog onOpenChange={(open) => !open && onCancel()} open={Boolean(qr)}>
      {qr && (
        <DialogPopup className="w-[min(96vw,26rem)]">
          <DialogHeader>
            <DialogTitle className="text-lg">Link WhatsApp</DialogTitle>
            <DialogDescription className="text-xs">
              On the phone: WhatsApp → Settings → Linked devices → Link a device, then scan this QR.
            </DialogDescription>
          </DialogHeader>
          <DialogPanel>
            <div className="grid justify-items-center gap-4">
              <div className={cn("rounded-xl border bg-white p-3", expired && "opacity-40 grayscale")}>
                {qr.qr_base64 ? (
                  // The QR comes from Evolution, drawn by WhatsApp's own pairing; nothing else leaves this server.
                  // eslint-disable-next-line @next/next/no-img-element
                  <img alt="WhatsApp pairing QR" className="size-56" src={qr.qr_base64.startsWith("data:") ? qr.qr_base64 : `data:image/png;base64,${qr.qr_base64}`} />
                ) : (
                  <div className="flex size-56 items-center justify-center text-muted-foreground text-sm">Waiting for the QR…</div>
                )}
              </div>
              <div className="text-muted-foreground text-xs">
                {expired ? "This QR has expired. Link again for a new one." : "The QR refreshes itself; the window switches to the linked card on its own."}
              </div>
            </div>
          </DialogPanel>
        </DialogPopup>
      )}
    </Dialog>
  );
}

/* ---------- the rail item ---------- */

/** The Channels item in the far-left rail: opens the Manage channels window over whatever page you are on. */
export function ChannelsButton() {
  return usePluginOn("channels") ? <ChannelsRailButton /> : null;
}

function ChannelsRailButton() {
  const { open } = useChannels();
  const q = useApi<ChannelsData>("/channels", { pollMs: 30_000 });
  const whatsapp = q.data?.channels.find((c) => c.kind === "whatsapp");
  const tone = dotTone(whatsapp?.status);
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            aria-label="Channels"
            className="relative flex size-9 items-center justify-center rounded-lg text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            onClick={open}
            type="button"
          />
        }
      >
        <MessagesSquareIcon className="size-4" strokeWidth={1.6} />
        <StatusDot className="absolute end-1 top-1 size-1.5" tone={tone} />
      </TooltipTrigger>
      <TooltipPopup side="right" sideOffset={10}>
        <span className="flex max-w-56 flex-col gap-0.5 text-start">
          <span className="font-medium">Channels</span>
          <span className="text-xs opacity-80">Talk to EDITH from WhatsApp and more</span>
        </span>
      </TooltipPopup>
    </Tooltip>
  );
}
