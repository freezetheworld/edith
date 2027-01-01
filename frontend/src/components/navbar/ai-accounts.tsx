"use client";

import { KeyRoundIcon, RefreshCwIcon, ShieldCheckIcon, WalletIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProviderLogo } from "@/components/provider-logo";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { timeAgo, tokens } from "@/lib/format";
import { cn } from "@/lib/utils";

type Window = { label: string; percent: number; resets_at: string | null; span_s?: number | null; status: "ok" | "high" | "limited" | "unknown"; detail: string };
type Account = {
  id: string;
  name: string;
  base_url: string;
  auth: "key" | "oauth";
  plan: string;
  kind: "balance" | "subscription" | "usage";
  balances: { currency: string; total: string; granted: string; topped_up: string; label: string; granted_label?: string; topped_up_label?: string }[];
  windows: Window[];
  spend: { label: string; usd: number; requests: number; input_tokens: number; cached_tokens: number; output_tokens: number }[];
  error: string;
  checked_at: string;
};
type Accounts = { accounts: Account[]; checked_at: string };

const LOW_BALANCE = 2; // USD: a prepaid balance below this shows as running low

function tone(pct: number, limited = false): string {
  if (limited || pct >= 100) return "var(--destructive)";
  if (pct >= 80) return "var(--warning)";
  return "var(--brand)";
}

function until(iso: string | null, now: number): string {
  if (!iso) return "";
  const s = Math.max(0, Math.round((Date.parse(iso) - now) / 1000));
  if (s < 60) return "resets now";
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `resets in ${d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`}`;
}

function money(v: string | number, currency = "USD"): string {
  const n = typeof v === "number" ? v : Number.parseFloat(v);
  if (!Number.isFinite(n)) return String(v);
  return new Intl.NumberFormat(undefined, { style: "currency", currency, maximumFractionDigits: 2 }).format(n);
}

/** The worst window on an account: what the chip ring and the card's header show. */
function worst(a: Account): Window | null {
  return a.windows.reduce<Window | null>((w, x) => (!w || x.percent > w.percent ? x : w), null);
}

function useNow(ms = 30_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

/* ---------- pieces ---------- */

function Ring({ pct, color, size = 18, children }: { pct: number; color: string; size?: number; children?: React.ReactNode }) {
  const r = size / 2 - 2;
  const c = 2 * Math.PI * r;
  return (
    <span className="relative inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <svg className="-rotate-90 absolute inset-0" height={size} viewBox={`0 0 ${size} ${size}`} width={size}>
        <circle cx={size / 2} cy={size / 2} fill="none" r={r} stroke="currentColor" strokeOpacity="0.15" strokeWidth="2" />
        <circle className="transition-[stroke-dasharray] duration-700 ease-out" cx={size / 2} cy={size / 2} fill="none" r={r} stroke={color} strokeDasharray={`${(c * Math.min(100, pct)) / 100} ${c}`} strokeLinecap="round" strokeWidth="2" />
      </svg>
      {children}
    </span>
  );
}

function short(iso: string | null, now: number): string {
  return until(iso, now).replace("resets in ", "").replace("resets now", "now");
}

/** One line per window: label, a bar with a tick where the clock is (fill past the tick = ahead of time), %, reset. */
function Meter({ w, now }: { w: Window; now: number }) {
  const limited = w.status === "limited";
  const color = tone(w.percent, limited);
  const elapsed = w.span_s && w.resets_at ? Math.max(0, Math.min(100, 100 - ((Date.parse(w.resets_at) - now) / 1000 / w.span_s) * 100)) : null;
  const ahead = elapsed != null && !limited && w.percent > elapsed + 10 && w.percent > 20;
  const tip = [`${w.label}: ${Math.round(w.percent)}% used`, until(w.resets_at, now), w.detail, ahead ? "ahead of pace" : "", elapsed != null ? `${Math.round(elapsed)}% of the window has passed` : ""].filter(Boolean).join(" · ");
  return (
    <div className="grid grid-cols-[6.5rem_1fr_2.25rem_3.75rem] items-center gap-2 text-[11px]" title={tip}>
      <span className="truncate text-muted-foreground">{w.label}</span>
      <div className="relative h-1.5 overflow-hidden rounded-full bg-foreground/10">
        <div
          className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-700 ease-out"
          style={{ width: `${Math.max(1.5, Math.min(100, w.percent))}%`, background: `linear-gradient(90deg, color-mix(in oklab, ${color} 55%, transparent), ${color})`, boxShadow: `0 0 6px color-mix(in oklab, ${color} 50%, transparent)` }}
        />
        {elapsed != null && <div className="absolute inset-y-0 w-px bg-foreground/70" style={{ left: `${elapsed}%` }} />}
      </div>
      <span className={cn("text-end font-semibold tabular-nums", ahead && "text-warning-foreground")} style={{ color: limited || w.percent >= 80 ? color : undefined }}>
        {Math.round(w.percent)}%
      </span>
      <span className="truncate text-end text-[10px] text-muted-foreground tabular-nums">{limited ? `out · ${short(w.resets_at, now)}` : short(w.resets_at, now)}</span>
    </div>
  );
}

function Row({ a, now, index }: { a: Account; now: number; index: number }) {
  const limited = a.windows.some((x) => x.status === "limited");
  const b = a.balances[0];
  const low = b ? Number.parseFloat(b.total) < LOW_BALANCE : false;
  const month = a.spend.find((s) => s.label.startsWith("30")) ?? a.spend.at(-1);
  return (
    <section className="anim-rise grid gap-1.5 px-1 py-2.5" style={{ "--d": `${index * 40}ms` } as React.CSSProperties}>
      <header className="flex items-center gap-2">
        <ProviderLogo baseUrl={a.base_url} className="size-3.5" />
        <span className="truncate font-medium text-[13px]">{a.name}</span>
        <span className="flex min-w-0 items-center gap-1 truncate text-[10px] text-muted-foreground">
          {a.auth === "oauth" ? <ShieldCheckIcon className="size-2.5 shrink-0" /> : <KeyRoundIcon className="size-2.5 shrink-0" />}
          <span className="truncate">{a.plan}</span>
        </span>
        {limited && <span className="shrink-0 rounded-full bg-destructive/15 px-1.5 text-[10px] text-destructive-foreground">Limited</span>}
        {b && (
          <span
            className={cn("ms-auto shrink-0 font-heading font-semibold text-sm tabular-nums", low && "text-warning-foreground")}
            title={`${b.granted_label ?? "Granted"} ${money(b.granted, b.currency)} · ${b.topped_up_label ?? "Topped up"} ${money(b.topped_up, b.currency)}${low ? " · running low" : ""}`}
          >
            {money(b.total, b.currency)}
          </span>
        )}
      </header>
      {a.error && <div className="truncate text-[11px] text-warning-foreground">{a.error}</div>}
      {a.windows.map((x) => (
        <Meter key={x.label} now={now} w={x} />
      ))}
      {month && (
        <div className="truncate text-[10px] text-muted-foreground tabular-nums">
          {month.label}: {money(month.usd)} · {month.requests.toLocaleString()} requests · {tokens(month.input_tokens + month.output_tokens)} tokens
          {month.input_tokens > 0 && ` · ${Math.round((month.cached_tokens / month.input_tokens) * 100)}% cached`}
        </div>
      )}
    </section>
  );
}

/* ---------- navbar entry ---------- */

/** AI accounts in the navbar: a ring per subscription (its fullest window) and the prepaid balance; the panel has it all. */
export function AiAccounts() {
  const [open, setOpen] = useState(false);
  const q = useApi<Accounts>("/system/accounts", { pollMs: open ? 60_000 : 180_000 });
  const [busy, setBusy] = useState(false);
  const now = useNow(open ? 15_000 : 60_000);
  const list = q.data?.accounts ?? [];
  const subs = list.filter((a) => a.windows.length);
  const balance = list.flatMap((a) => a.balances).filter((b) => b.currency === "USD").reduce((n, b) => n + (Number.parseFloat(b.total) || 0), 0);
  const hasBalance = list.some((a) => a.balances.length);
  const limitedCount = list.filter((a) => a.windows.some((w) => w.status === "limited")).length;
  const warnCount = list.filter((a) => !a.windows.some((w) => w.status === "limited") && a.windows.some((w) => w.status === "high")).length;

  const refresh = async () => {
    setBusy(true);
    try {
      q.setData(await api<Accounts>("/system/accounts?refresh=true"));
    } catch {
      q.reload();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Popover onOpenChange={setOpen} open={open}>
      <PopoverTrigger
        aria-label="AI balances and usage limits"
        className={cn(
          "hidden h-7 items-center gap-1.5 rounded-full border px-2 text-muted-foreground text-xs outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring md:flex",
          open && "bg-accent text-foreground",
        )}
      >
        {subs.length === 0 && !hasBalance && <WalletIcon className="size-3.5" />}
        <span className="-space-x-1 flex items-center">
          {subs.map((a) => {
            const w = worst(a);
            return w ? (
              <span className="rounded-full bg-background" key={a.id} title={`${a.name}: ${Math.round(w.percent)}% of ${w.label}`}>
                <Ring color={tone(w.percent, w.status === "limited")} pct={w.percent}>
                  <ProviderLogo baseUrl={a.base_url} className="size-2.5" />
                </Ring>
              </span>
            ) : null;
          })}
        </span>
        {hasBalance && (
          <>
            {subs.length > 0 && <span className="h-3 w-px bg-border" />}
            <WalletIcon className="size-3" />
            <span className={cn("tabular-nums", balance < LOW_BALANCE && "text-warning-foreground")}>{money(balance)}</span>
          </>
        )}
      </PopoverTrigger>
      <PopoverPopup align="end" className="w-[min(440px,calc(100vw-16px))]" sideOffset={8} viewportClassName="max-h-[calc(100dvh-4.5rem)]">
        <div className="grid gap-2">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="font-heading font-semibold text-base">AI accounts</div>
              <div className="text-muted-foreground text-xs">
                {subs.length} subscription{subs.length === 1 ? "" : "s"}
                {hasBalance && ` · ${money(balance)} prepaid`}
                {limitedCount > 0 && <span className="text-destructive-foreground"> · {limitedCount} limited</span>}
                {warnCount > 0 && <span className="text-warning-foreground"> · {warnCount} near limit</span>}
              </div>
            </div>
            <button
              className="flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-muted-foreground text-xs outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
              disabled={busy}
              onClick={refresh}
              type="button"
            >
              <RefreshCwIcon className={cn("size-3", busy && "animate-spin")} />
              {q.data ? timeAgo(q.data.checked_at, now) : "…"}
            </button>
          </div>

          {q.loading && <div className="py-10 text-center text-muted-foreground text-sm">Asking every provider…</div>}
          {q.error && !q.data && <div className="py-6 text-center text-muted-foreground text-sm">Could not load: {q.error}</div>}
          {list.length > 0 && (
            <div className="divide-y rounded-lg border bg-background/40 px-2">
              {list.map((a, i) => (
                <Row a={a} index={i} key={a.id} now={now} />
              ))}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 text-[10px] text-muted-foreground">
            <span>Tick = time passed in the window · hover a bar for details</span>
            <Link className="shrink-0 underline-offset-2 hover:text-foreground hover:underline" href="/settings/ai-providers" onClick={() => setOpen(false)}>
              Manage providers
            </Link>
          </div>
        </div>
      </PopoverPopup>
    </Popover>
  );
}
