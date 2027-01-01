"use client";

import { CheckIcon, CircleAlertIcon, CopyIcon, ExternalLinkIcon, KeyRoundIcon, PencilIcon, PlusIcon, RefreshCwIcon, Trash2Icon, UserRoundIcon, WalletIcon } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { PeakBadge, PricingLine } from "@/components/provider-pricing";
import { ProviderLogo } from "@/components/provider-logo";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogFooter, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { type EndpointKind, formatPrice, hostOf, type KeyBalance, type ModelPrice, type OwnEndpoint, type PricingNow, type Provider, type ProviderEndpoint, type ProviderSpeed, type ProviderTest, SPEED_TIER, seconds } from "@/lib/providers";
import { cn } from "@/lib/utils";
import { ModelCombobox, num, PeakEditor, type PeakState, peakState, schedule, str } from "./provider-dialog";

type Tab = "overview" | "keys" | "pricing" | "endpoints";

/** Sign-in and key state for the provider in the sheet, owned by the list above so one poll loop serves both. */
export type ProviderAccount = {
  mode: "key" | "login";
  signedIn: boolean;
  email: string | null;
  expired: boolean;
  /** The sign-in link to show while waiting for the browser approval, if a sign-in is running. */
  link: string | null;
  copied: boolean;
  signIn: () => void;
  signOut: () => void;
  copyLink: () => void;
};
type LoginState = { url: string; code?: string; waiting: boolean; error?: string };

const TABS: { id: Tab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "keys", label: "Keys and accounts" },
  { id: "pricing", label: "Pricing and peak hours" },
  { id: "endpoints", label: "Endpoints" },
];

const ago = (at: number | string) => {
  const t = typeof at === "number" ? at * 1000 : Date.parse(at);
  const s = Math.max(0, (Date.now() - t) / 1000);
  return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t).toLocaleDateString();
};

export function ProviderDetails({ provider, speed, onClose, onChanged, onRemove, initialTab = "overview" }: {
  provider: Provider | null;
  speed?: ProviderSpeed;
  onClose: () => void;
  onChanged: () => void;
  onRemove: (p: Provider) => void;
  initialTab?: Tab;
}) {
  return (
    <Dialog onOpenChange={(o) => !o && onClose()} open={provider !== null}>
      {provider && <Details initialTab={initialTab} key={provider.id} onChanged={onChanged} onClose={onClose} onRemove={onRemove} p={provider} speed={speed} />}
    </Dialog>
  );
}

function Details({ p, speed, onChanged, onRemove, onClose, initialTab }: { p: Provider; speed?: ProviderSpeed; onChanged: () => void; onRemove: (p: Provider) => void; onClose: () => void; initialTab: Tab }) {
  const [tab, setTab] = useState<Tab>(initialTab);
  const [testing, setTesting] = useState<ProviderTest | "testing" | null>(null);
  const [link, setLink] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [copied, setCopied] = useState(false);
  const [waiting, setWaiting] = useState(false);

  // Signing in happens in another window (nothing opens one on a headless server); this watches until it lands and fills in the
  // link once the CLI prints it (a cold start takes several seconds).
  useEffect(() => {
    if (!waiting) return;
    let tries = 0;
    const id = setInterval(() => {
      void api<LoginState>(`/providers/${p.id}/login`)
        .then((state) => {
          if (state.url) setLink(state.url);
          if (state.code) setCode(state.code);
          if (!state.waiting) {
            setWaiting(false);
            setLink(null);
            if (state.error) fail(new Error(state.error), "Sign-in stopped");
            onChanged();
          }
        })
        .catch(() => {
          /* keep trying */
        });
      if (++tries > 40) setWaiting(false);
    }, 3000);
    return () => clearInterval(id);
  }, [waiting, p.id, onChanged]);

  const signIn = async () => {
    try {
      setWaiting(true);
      setLink(null);
      setCode("");
      const res = await api<LoginState>(`/providers/${p.id}/login`, { method: "POST" });
      setLink(res.url || null);
      setCode(res.code ?? "");
      setCopied(false);
      setWaiting(res.waiting);
      if (!res.waiting && res.error) fail(new Error(res.error), "Sign-in stopped");
      else notify(res.url ? "Open the sign-in link shown at the top and approve it" : "Getting the sign-in link…");
      onChanged();
    } catch (error) {
      setWaiting(false);
      fail(error, "Could not start the sign-in");
    }
  };

  const signOut = async () => {
    try {
      await api(`/providers/${p.id}/logout`, { method: "POST" });
      setLink(null);
      setWaiting(false);
      onChanged();
      notify("Signed out");
    } catch (error) {
      fail(error, "Could not sign out");
    }
  };

  const copyLink = async () => {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
    } catch {
      /* clipboard blocked: the field is selectable */
    }
    setCopied(true);
  };

  const account: ProviderAccount = {
    mode: p.auth === "login" ? "login" : "key",
    signedIn: Boolean(p.login?.signed_in),
    email: p.login?.email ?? null,
    expired: Boolean(p.login?.expired),
    link,
    copied,
    signIn: () => void signIn(),
    signOut: () => void signOut(),
    copyLink: () => void copyLink(),
  };
  const patch = async (body: Record<string, unknown>, done = "Saved") => {
    try {
      await api(`/providers/${p.id}`, { method: "PATCH", body });
      notify(done);
      onChanged();
      return true;
    } catch (error) {
      fail(error, "Could not save");
      return false;
    }
  };
  const test = async () => {
    setTesting("testing");
    try {
      setTesting(await api<ProviderTest>(`/providers/${p.id}/test`, { method: "POST" }));
    } catch (error) {
      setTesting({ ok: false, message: error instanceof Error ? error.message : "Test failed." } as ProviderTest);
    }
  };
  const makeDefault = async () => {
    try {
      await api(`/providers/${p.id}/default`, { method: "POST" });
      notify(`${p.name} is now the default`);
      onChanged();
    } catch (error) {
      fail(error);
    }
  };

  return (
    <DialogPopup className="bg-background sm:max-h-[min(88vh,46rem)] sm:max-w-4xl">
      <header className="flex flex-wrap items-start gap-4 border-b px-6 pt-6 pb-4">
        <span className="flex size-14 shrink-0 items-center justify-center rounded-2xl border bg-background"><ProviderLogo baseUrl={p.base_url} className="size-8" /></span>
        <div className="min-w-0 flex-1">
          <DialogTitle className="flex flex-wrap items-center gap-2 text-lg">
            {p.name}
            {p.is_default && <Pill tone="brand">Default</Pill>}
            {p.plan === "paid" && <Pill tone="ok">Paid</Pill>}
            <PeakBadge pricing={p.pricing_now} />
          </DialogTitle>
          <p className="truncate font-mono text-muted-foreground text-xs">{p.base_url}</p>
          {testing && testing !== "testing" && <p className={cn("mt-1 text-xs", testing.ok ? "text-success-foreground" : "text-destructive-foreground")}>{testing.ok ? `Connected in ${testing.ms} ms.` : testing.message}</p>}
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          <Button disabled={testing === "testing"} onClick={() => void test()} size="sm" variant="outline">{testing === "testing" ? "Testing…" : "Test connection"}</Button>
          {!p.is_default && <Button onClick={() => void makeDefault()} size="sm" variant="outline">Make default</Button>}
        </div>
      </header>
      {waiting && !link && (
        <div className="flex items-center gap-2 border-b bg-brand/5 px-6 py-3 text-muted-foreground text-xs">Getting the sign-in link from OpenCode… this can take a few seconds.</div>
      )}
      {link && (
        <div className="flex flex-wrap items-center gap-2 border-b bg-brand/5 px-6 py-3">
          <span className="min-w-0 flex-1 text-muted-foreground text-xs">
            Copy this link into any browser and approve the sign-in{code ? <> (code <b className="font-mono text-foreground">{code}</b>)</> : null}. This page updates once you approve.
          </span>
          <Input aria-label="Sign-in link" className="min-w-0 flex-1 basis-64 font-mono text-xs" onFocus={(e) => e.currentTarget.select()} readOnly value={link} />
          <Button onClick={account.copyLink} size="xs" variant="outline">{copied ? <CheckIcon /> : <CopyIcon />} {copied ? "Copied" : "Copy"}</Button>
          <Button onClick={() => window.open(link, "_blank", "noopener")} size="xs" variant="outline"><ExternalLinkIcon /> Open</Button>
        </div>
      )}
      <nav aria-label="Provider details" className="flex gap-1 overflow-x-auto border-b px-4" role="tablist">
        {TABS.map((t) => (
          <button aria-selected={tab === t.id} className={cn("-mb-px whitespace-nowrap border-b-2 px-3 py-2.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring", tab === t.id ? "border-brand font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")} key={t.id} onClick={() => setTab(t.id)} role="tab" type="button">
            {t.label}
            {t.id === "keys" && (p.keys?.length ?? 0) > 1 && <span className="ms-1.5 rounded-full bg-muted px-1.5 text-[10px]">{p.keys!.length}</span>}
          </button>
        ))}
      </nav>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5" role="tabpanel">
        {tab === "overview" && <Overview account={account} p={p} patch={patch} speed={speed} />}
        {tab === "keys" && <Keys account={account} p={p} patch={patch} />}
        {tab === "pricing" && <Pricing onChanged={onChanged} p={p} patch={patch} />}
        {tab === "endpoints" && <Endpoints p={p} patch={patch} />}
      </div>
      <DialogFooter className="justify-between">
        <Button className="me-auto" onClick={() => onRemove(p)} size="sm" variant="ghost"><Trash2Icon /> Remove provider</Button>
        <Button onClick={onClose} size="sm" variant="outline">Done</Button>
      </DialogFooter>
    </DialogPopup>
  );
}

// ---------- small parts ----------

function Pill({ tone, children }: { tone: "brand" | "ok" | "warn" | "bad" | "muted"; children: ReactNode }) {
  const tones = { brand: "bg-brand/10 text-brand", ok: "bg-success/12 text-success-foreground", warn: "bg-warning/15 text-warning-foreground", bad: "bg-destructive/12 text-destructive-foreground", muted: "bg-muted text-muted-foreground" };
  return <span className={cn("inline-flex items-center gap-1 rounded-full px-2 py-px font-medium text-[11px]", tones[tone])}>{children}</span>;
}

/** A read-first row: label on the left, value on the right; Edit swaps the value for its editor. */
function Line({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div className="grid gap-1 border-b py-3 last:border-b-0 sm:grid-cols-[11rem_minmax(0,1fr)] sm:gap-6">
      <dt className="text-muted-foreground text-sm">{label}</dt>
      <dd className="flex min-w-0 flex-col gap-1 text-sm">{children}{hint && <span className="text-muted-foreground text-xs">{hint}</span>}</dd>
    </div>
  );
}

function Editable({ value, render, onSave, editor }: { value: string; render?: ReactNode; onSave: (v: string) => Promise<boolean>; editor?: (v: string, set: (v: string) => void) => ReactNode }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  if (!editing)
    return (
      <span className="group flex min-w-0 items-center gap-2">
        <span className="min-w-0 truncate">{render ?? (value || <span className="text-muted-foreground">Not set</span>)}</span>
        <Button aria-label="Edit" className="opacity-60 group-hover:opacity-100" onClick={() => { setDraft(value); setEditing(true); }} size="icon-sm" variant="ghost"><PencilIcon /></Button>
      </span>
    );
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span className="min-w-0 flex-1">{editor ? editor(draft, setDraft) : <Input autoFocus onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setEditing(false)} value={draft} />}</span>
      <Button onClick={async () => { if (await onSave(draft)) setEditing(false); }} size="sm">Save</Button>
      <Button onClick={() => setEditing(false)} size="sm" variant="ghost">Cancel</Button>
    </span>
  );
}

// ---------- Overview ----------

function Overview({ p, patch, speed, account }: { p: Provider; patch: (b: Record<string, unknown>, done?: string) => Promise<boolean>; speed?: ProviderSpeed; account: ProviderAccount | null }) {
  return (
    <dl>
      <Line label="Name"><Editable onSave={(name) => patch({ name })} value={p.name} /></Line>
      <Line hint="Any service with OpenAI-style chat completions." label="Address"><Editable onSave={(base_url) => patch({ base_url })} render={<span className="font-mono text-xs">{p.base_url}</span>} value={p.base_url} /></Line>
      <Line label="Default model">
        <Editable editor={(v, set) => <ModelCombobox apiKey="" baseUrl={p.base_url} onChange={set} providerId={p.id} value={v} />} onSave={(default_model) => patch({ default_model })} render={<span className="font-mono text-xs">{p.default_model}</span>} value={p.default_model} />
      </Line>
      <Line hint="Paid subscriptions are tried first; free providers take over when they are out of usage or down." label="Plan">
        <label className="flex items-center gap-2.5"><Switch checked={p.plan === "paid"} onCheckedChange={(paid) => void patch({ plan: paid ? "paid" : "free" })} /> {p.plan === "paid" ? "Paid subscription" : "Free or pay as you go"}</label>
      </Line>
      <Line label="Sign-in">
        {p.auth === "login" ? (
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
            <span className={p.login?.signed_in ? undefined : "text-warning-foreground"}>
              {p.login?.signed_in ? `OpenCode account${p.login.email ? ` (${p.login.email})` : ""}` : p.login?.expired ? "Sign-in expired" : "Not signed in"}
            </span>
            {account && (
              <>
                {p.login?.signed_in && <Button onClick={account.signOut} size="xs" variant="ghost">Sign out</Button>}
                <Button onClick={account.signIn} size="xs" variant="outline">{p.login?.signed_in ? "Sign in again" : "Sign in"}</Button>
              </>
            )}
          </span>
        ) : (
          `${p.keys?.length ?? 0} key${p.keys?.length === 1 ? "" : "s"}`
        )}
      </Line>
      <Line label="Health">
        {speed?.selectable ? (
          <span className="flex flex-wrap items-center gap-2">
            <Pill tone={speed.tier === "down" ? "bad" : speed.tier === "slow" ? "warn" : "ok"}>{SPEED_TIER[speed.tier].label}</Pill>
            {speed.ttft_ms != null && <span className="text-muted-foreground">{seconds(speed.ttft_ms)} to first word{speed.tokens_per_s != null ? ` · ${Math.round(speed.tokens_per_s)} tok/s` : ""}</span>}
            {speed.success_rate != null && <span className="text-muted-foreground">· {Math.round(speed.success_rate * 100)}% ok over {speed.samples}</span>}
          </span>
        ) : (
          <span className="text-muted-foreground">No calls measured yet.</span>
        )}
      </Line>
      {(p.data_use || p.data_use_models) && (
        <Line label="Your data">
          <span className="flex items-start gap-1.5 text-warning-foreground"><CircleAlertIcon className="mt-0.5 size-4 shrink-0" />{(p.data_use ?? p.data_use_models)?.note}</span>
        </Line>
      )}
    </dl>
  );
}

// ---------- Keys and accounts ----------

function Keys({ p, patch, account }: { p: Provider; patch: (b: Record<string, unknown>, done?: string) => Promise<boolean>; account: ProviderAccount | null }) {
  const [balances, setBalances] = useState<{ supported: boolean; keys: KeyBalance[] } | null>(null);
  const [adding, setAdding] = useState<{ label: string; key: string } | null>(null);
  const [replacing, setReplacing] = useState<{ id: string; key: string } | null>(null);
  const load = () => void api<{ supported: boolean; keys: KeyBalance[] }>(`/providers/${p.id}/balances`).then(setBalances).catch(() => setBalances({ supported: false, keys: [] }));
  useEffect(load, [p.id]);
  const extras = (p.keys ?? []).filter((k) => k.id !== "main");
  const save = (next: { id?: string; label: string; api_key?: string; enabled: boolean }[], done: string) => patch({ extra_keys: next }, done);
  const current = extras.map((k) => ({ id: k.id, label: k.label, enabled: k.enabled }));

  if (p.auth === "login")
    return (
      <div className="flex flex-col gap-4">
        <p className="text-muted-foreground text-sm">This provider signs in with your OpenCode account instead of API keys. Every call uses that account&apos;s models and quota.</p>
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3">
          <span className="flex min-w-0 items-center gap-2.5">
            <UserRoundIcon className="size-4 shrink-0 text-muted-foreground" />
            <span className="flex min-w-0 flex-col">
              <span className="font-medium text-sm">{p.login?.signed_in ? p.login.email || "Signed in" : p.login?.expired ? "Sign-in expired" : "Not signed in"}</span>
              <span className="text-muted-foreground text-xs">{p.login?.signed_in ? "Sign out to use a different account." : "Sign in to let Sanctuary call this provider."}</span>
            </span>
          </span>
          {account && (
            <span className="flex items-center gap-2">
              <Button onClick={account.signIn} size="sm" variant={p.login?.signed_in ? "outline" : "default"}>{p.login?.signed_in ? "Sign in again" : "Sign in"}</Button>
              {p.login?.signed_in && <Button onClick={account.signOut} size="sm" variant="ghost">Sign out</Button>}
            </span>
          )}
        </div>
      </div>
    );
  return (
    <div className="flex flex-col gap-4">
      <p className="text-muted-foreground text-sm">Keys are tried in this order. When one is out of quota or refused, it rests and the next one answers, before Auto moves to another provider. Each can be a different account or subscription.</p>
      <ul className="flex flex-col divide-y rounded-xl border">
        {(p.keys ?? []).map((k) => {
          const bal = balances?.keys.find((b) => b.key_id === k.id);
          const isMain = k.id === "main";
          return (
            <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3" key={k.id}>
              <KeyRoundIcon className="size-4 shrink-0 text-muted-foreground" />
              <div className="flex min-w-0 flex-1 flex-col">
                <span className="flex flex-wrap items-center gap-2 font-medium text-sm">
                  {isMain ? k.label : <Editable onSave={(label) => save(current.map((c) => (c.id === k.id ? { ...c, label } : c)), "Renamed")} value={k.label} />}
                  {k.resting_until ? <Pill tone="warn">Resting until {new Date(k.resting_until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</Pill> : k.enabled ? <Pill tone="ok">Active</Pill> : <Pill tone="muted">Off</Pill>}
                </span>
                <span className="font-mono text-muted-foreground text-xs">•••• {k.hint}</span>
              </div>
              {balances?.supported && (
                <span className="flex items-center gap-1.5 text-sm tabular-nums" title={bal?.balances.map((b) => `granted ${b.granted ?? "?"}, topped up ${b.topped_up ?? "?"}`).join("; ")}>
                  <WalletIcon className="size-4 text-muted-foreground" />
                  {bal ? (bal.ok ? bal.balances.map((b) => `${b.total} ${b.currency}`).join(", ") || "–" : <span className="text-destructive-foreground text-xs">{bal.note}</span>) : "…"}
                </span>
              )}
              {replacing?.id === k.id ? (
                <span className="flex w-full items-center gap-2 sm:w-auto">
                  <Input autoFocus autoComplete="off" className="sm:w-64" onChange={(e) => setReplacing({ id: k.id, key: e.target.value })} placeholder="Paste the new key" type="password" value={replacing.key} />
                  <Button disabled={!replacing.key.trim()} onClick={async () => { const ok = isMain ? await patch({ api_key: replacing.key }, "Key replaced") : await save(current.map((c) => (c.id === k.id ? { ...c, api_key: replacing.key } : c)), "Key replaced"); if (ok) { setReplacing(null); load(); } }} size="sm">Save</Button>
                  <Button onClick={() => setReplacing(null)} size="sm" variant="ghost">Cancel</Button>
                </span>
              ) : (
                <span className="flex items-center gap-1">
                  {!isMain && <Switch aria-label={`Use ${k.label}`} checked={k.enabled} onCheckedChange={(enabled) => void save(current.map((c) => (c.id === k.id ? { ...c, enabled } : c)), enabled ? "Key on" : "Key off")} />}
                  <Button onClick={() => setReplacing({ id: k.id, key: "" })} size="sm" variant="ghost">Replace</Button>
                  {!isMain && <Button aria-label={`Remove ${k.label}`} onClick={() => void save(current.filter((c) => c.id !== k.id), "Key removed")} size="icon-sm" variant="ghost"><Trash2Icon /></Button>}
                </span>
              )}
            </li>
          );
        })}
        {adding && (
          <li className="flex flex-wrap items-center gap-2 bg-muted/30 px-4 py-3">
            <Input aria-label="Name" className="sm:w-48" onChange={(e) => setAdding({ ...adding, label: e.target.value })} value={adding.label} />
            <Input aria-label="API key" autoComplete="off" autoFocus className="min-w-0 flex-1" onChange={(e) => setAdding({ ...adding, key: e.target.value })} placeholder="Paste the key" type="password" value={adding.key} />
            <Button disabled={!adding.key.trim()} onClick={async () => { if (await save([...current, { label: adding.label, api_key: adding.key, enabled: true }], "Key added")) { setAdding(null); load(); } }} size="sm">Add</Button>
            <Button onClick={() => setAdding(null)} size="sm" variant="ghost">Cancel</Button>
          </li>
        )}
      </ul>
      {!adding && <Button className="self-start" onClick={() => setAdding({ label: `Account ${(p.keys?.length ?? 0) + 1}`, key: "" })} size="sm" variant="outline"><PlusIcon /> Add a key or account</Button>}
      {balances && !balances.supported && <p className="text-muted-foreground text-xs">This provider has no balance endpoint we know of, so balances are not shown. Register one under Endpoints.</p>}
    </div>
  );
}

// ---------- Pricing and peak hours ----------

type Row = { model: string; input: string; cached: string; output: string; off_peak?: unknown };

function Pricing({ p, patch, onChanged }: { p: Provider; patch: (b: Record<string, unknown>, done?: string) => Promise<boolean>; onChanged: () => void }) {
  const [refreshing, setRefreshing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [editPrices, setEditPrices] = useState<Row[] | null>(null);
  const [editPeak, setEditPeak] = useState<PeakState | null>(null);
  const timed = Boolean(p.price_schedule && "peak" in p.price_schedule && p.price_schedule.peak?.length);
  const factor = p.pricing_now?.off_peak_factor ?? 1;
  const stored = Object.entries(p.model_prices ?? {}) as [string, ModelPrice & { off_peak?: Partial<ModelPrice> }][];

  const refresh = async () => {
    setRefreshing(true);
    setNote(null);
    try {
      const r = await api<{ saved: boolean; discovery: { found: boolean; estimate: boolean; source: string; models: Record<string, ModelPrice>; tried: { source: string; ok: boolean; note: string }[] } }>(`/providers/${p.id}/refresh-prices`, { method: "POST" });
      if (r.saved) notify("Prices updated");
      else setNote(r.discovery.found ? `Only estimates were found (${r.discovery.source}). Nothing was changed.` : `No prices found: ${r.discovery.tried.map((t) => `${t.source} – ${t.note}`).join("; ")}`);
      onChanged();
    } catch (error) {
      fail(error, "Could not look up prices");
    } finally {
      setRefreshing(false);
    }
  };

  const src = p.pricing_source;
  const offOf = (price: ModelPrice & { off_peak?: Partial<ModelPrice> }, k: keyof ModelPrice) => price.off_peak?.[k] ?? (price[k] == null ? null : (price[k] as number) * factor);
  const usd = (n: number | null | undefined) => (n == null ? "–" : `$${Number(n.toFixed(4))}`);

  return (
    <div className="flex flex-col gap-6">
      <section className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="font-medium">Prices per million tokens</h3>
            <p className="text-muted-foreground text-xs">
              {src?.url ? (
                <>From the {src.source?.toLowerCase()} <a className="font-mono underline" href={src.url} rel="noreferrer" target="_blank">{hostOf(src.url)}</a>{src.at && `, ${ago(src.at)}`}{src.estimate ? " (an estimate)" : ""}.</>
              ) : (
                "Entered by hand, or from the preset. Refresh to check them against the provider."
              )}
            </p>
          </div>
          <div className="flex gap-2">
            <Button disabled={refreshing} onClick={() => void refresh()} size="sm" variant="outline"><RefreshCwIcon className={cn(refreshing && "motion-safe:animate-spin")} /> {refreshing ? "Checking…" : "Refresh from source"}</Button>
            {!editPrices && <Button onClick={() => setEditPrices(stored.map(([model, v]) => ({ model, input: str(v.input), cached: str(v.cached_input), output: str(v.output), off_peak: v.off_peak })))} size="sm" variant="ghost"><PencilIcon /> Edit</Button>}
          </div>
        </div>
        {note && <p className="rounded-lg bg-muted/50 px-3 py-2 text-muted-foreground text-xs">{note}</p>}
        <PricingLine pricing={p.pricing_now} />
        {editPrices ? (
          <PriceTable onCancel={() => setEditPrices(null)} onSave={async (rows) => { const ok = await patch({ model_prices: Object.fromEntries(rows.filter((r) => r.model.trim()).map((r) => [r.model.trim(), { input: num(r.input), cached_input: num(r.cached), output: num(r.output), ...(r.off_peak ? { off_peak: r.off_peak } : {}) }])) }, "Prices saved"); if (ok) setEditPrices(null); }} rows={editPrices} setRows={setEditPrices} />
        ) : stored.length ? (
          <div className="overflow-x-auto rounded-xl border">
            <table className="w-full text-sm">
              <thead className="bg-muted/40 text-muted-foreground text-xs">
                <tr>
                  <th className="px-3 py-2 text-start font-normal">Model</th>
                  <th className="px-3 py-2 text-end font-normal">Now</th>
                  {timed && <th className="px-3 py-2 text-end font-normal">Peak</th>}
                  {timed && <th className="px-3 py-2 text-end font-normal">Off-peak</th>}
                  <th className="px-3 py-2 text-end font-normal">Cached input</th>
                </tr>
              </thead>
              <tbody>
                {stored.slice(0, 100).map(([model, v]) => (
                  <tr className="border-t" key={model}>
                    <td className="px-3 py-2 font-mono text-xs">{model}{model === p.default_model && <span className="ms-2 rounded-full bg-muted px-1.5 py-px font-sans text-[10px] text-muted-foreground">Default</span>}</td>
                    <td className="px-3 py-2 text-end text-xs tabular-nums" title={p.pricing_now?.estimates?.[model]}>{formatPrice(p.pricing_now?.models?.[model], Boolean(p.pricing_now?.estimates?.[model])) || "–"}</td>
                    {timed && <td className="px-3 py-2 text-end text-xs tabular-nums">{usd(v.input)} in · {usd(v.output)} out</td>}
                    {timed && <td className="px-3 py-2 text-end text-success-foreground text-xs tabular-nums">{usd(offOf(v, "input"))} in · {usd(offOf(v, "output"))} out</td>}
                    <td className="px-3 py-2 text-end text-muted-foreground text-xs tabular-nums">{usd(v.cached_input)}{timed ? ` / ${usd(offOf(v, "cached_input"))}` : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {stored.length > 100 && <p className="border-t px-3 py-2 text-muted-foreground text-xs">{stored.length - 100} more models priced.</p>}
          </div>
        ) : (
          <EstimatedPrices pricing={p.pricing_now} />
        )}
      </section>

      <section className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="font-medium">Peak hours</h3>
            <p className="text-muted-foreground text-xs">{timed ? p.pricing_now?.summary : "One price at every hour."}{src?.peak_hours && " Read from the pricing page."}</p>
          </div>
          {!editPeak && (
            <div className="flex gap-2">
              <Button onClick={() => setEditPeak(peakState(p.price_schedule))} size="sm" variant="ghost"><PencilIcon /> {timed ? "Edit" : "Set peak hours"}</Button>
              {timed && <Button onClick={() => void patch({ price_schedule: {} }, "Peak hours removed")} size="sm" variant="ghost">Remove</Button>}
            </div>
          )}
        </div>
        {timed && !editPeak && <WeekStrip p={p} />}
        {editPeak && (
          <div className="flex flex-col gap-3 rounded-xl border p-4">
            <PeakEditor onChange={setEditPeak} value={editPeak} />
            <div className="flex gap-2">
              <Button onClick={async () => { if (await patch({ price_schedule: schedule(editPeak) }, "Peak hours saved")) setEditPeak(null); }} size="sm">Save peak hours</Button>
              <Button onClick={() => setEditPeak(null)} size="sm" variant="ghost">Cancel</Button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

/** The week at a glance: 7 rows of 24 hours, peak hours shaded, the current hour marked. Times in the schedule's zone. */
function WeekStrip({ p }: { p: Provider }) {
  const s = p.price_schedule && "peak" in p.price_schedule ? p.price_schedule : null;
  if (!s) return null;
  const days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
  const span = (d: string) => { const [a, b] = d.split("-"); const i = days.indexOf(a), j = days.indexOf(b ?? a); return i <= j ? days.slice(i, j + 1) : [...days.slice(i), ...days.slice(0, j + 1)]; };
  const hm = (t: string) => { const [h, m] = t.split(":").map(Number); return h + m / 60; };
  const peak = (day: string, hour: number) => s.peak.some((w) => span(w.days).includes(day) && hour >= hm(w.from) && hour < (hm(w.to) || 24));
  const now = new Date();
  const utc = s.tz === "UTC";
  const today = days[(utc ? now.getUTCDay() : now.getDay()) === 0 ? 6 : (utc ? now.getUTCDay() : now.getDay()) - 1];
  const hour = utc ? now.getUTCHours() : now.getHours();
  return (
    <div className="overflow-x-auto">
      <div className="grid min-w-[36rem] grid-cols-[2.5rem_repeat(24,minmax(0,1fr))] gap-px text-[10px] text-muted-foreground">
        <span />
        {Array.from({ length: 24 }, (_, h) => <span className="text-center" key={h}>{h % 3 === 0 ? String(h).padStart(2, "0") : ""}</span>)}
        {days.map((d) => (
          <div className="contents" key={d}>
            <span className={cn("pe-1 text-end capitalize", d === today && "font-medium text-foreground")}>{d}</span>
            {Array.from({ length: 24 }, (_, h) => (
              <span className={cn("h-4 rounded-[2px]", peak(d, h) ? "bg-warning/50" : "bg-success/20", d === today && h === hour && "ring-2 ring-foreground")} key={h} title={`${d} ${String(h).padStart(2, "0")}:00 ${s.tz}: ${peak(d, h) ? "peak" : "off-peak"}`} />
            ))}
          </div>
        ))}
      </div>
      <p className="mt-2 flex gap-4 text-muted-foreground text-xs"><span><span className="me-1 inline-block size-2.5 rounded-sm bg-warning/50" />Peak</span><span><span className="me-1 inline-block size-2.5 rounded-sm bg-success/20" />Off-peak</span><span>Hours in {s.tz}; the ring is now.</span></p>
    </div>
  );
}

function PriceTable({ rows, setRows, onSave, onCancel }: { rows: Row[]; setRows: (r: Row[]) => void; onSave: (r: Row[]) => void; onCancel: () => void }) {
  const update = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="flex flex-col gap-2">
      <div className="overflow-x-auto rounded-xl border">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-muted-foreground text-xs"><tr><th className="px-2 py-2 text-start font-normal">Model</th><th className="px-2 py-2 text-start font-normal">Input</th><th className="px-2 py-2 text-start font-normal">Cached</th><th className="px-2 py-2 text-start font-normal">Output</th><th /></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr className="border-t" key={i}>
                <td className="p-1"><Input aria-label="Model" className="h-8 font-mono text-xs" onChange={(e) => update(i, { model: e.target.value })} value={r.model} /></td>
                {(["input", "cached", "output"] as const).map((k) => <td className="w-24 p-1" key={k}><Input aria-label={`${r.model} ${k}`} className="h-8 tabular-nums" inputMode="decimal" onChange={(e) => update(i, { [k]: e.target.value })} value={r[k]} /></td>)}
                <td className="w-9 p-1"><Button aria-label={`Remove ${r.model}`} onClick={() => setRows(rows.filter((_, j) => j !== i))} size="icon-sm" variant="ghost"><Trash2Icon /></Button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => setRows([...rows, { model: "", input: "", cached: "", output: "" }])} size="sm" variant="outline"><PlusIcon /> Add a model</Button>
        <span className="flex-1" />
        <Button onClick={onCancel} size="sm" variant="ghost">Cancel</Button>
        <Button onClick={() => onSave(rows)} size="sm"><CheckIcon /> Save prices</Button>
      </div>
      <p className="text-muted-foreground text-xs">With peak hours set, these are the peak prices.</p>
    </div>
  );
}

// ---------- Endpoints ----------

const KIND_LABEL: Record<EndpointKind, string> = { chat: "Chat", models: "Models", balance: "Balance", pricing: "Pricing", status: "Status", docs: "Docs", other: "Other" };

function Endpoints({ p, patch }: { p: Provider; patch: (b: Record<string, unknown>, done?: string) => Promise<boolean> }) {
  const [list, setList] = useState<ProviderEndpoint[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [adding, setAdding] = useState<OwnEndpoint | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const load = () => void api<ProviderEndpoint[]>(`/providers/${p.id}/endpoints`).then(setList).catch((e) => fail(e, "Could not load endpoints"));
  useEffect(load, [p.id, p.endpoints?.length]);
  const check = async () => {
    setChecking(true);
    try {
      setList(await api<ProviderEndpoint[]>(`/providers/${p.id}/endpoints/check`, { method: "POST" }));
    } catch (error) {
      fail(error, "Could not check the endpoints");
    } finally {
      setChecking(false);
    }
  };
  const own = (list ?? []).filter((e) => e.source === "yours").map(({ id, label, url, method, kind, purpose, auth }) => ({ id, label, url, method, kind, purpose, auth }));
  const copy = async (url: string) => { try { await navigator.clipboard.writeText(url); setCopied(url); } catch { /* selectable anyway */ } };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-xl text-muted-foreground text-sm">
          {list?.some((e) => e.source === "known") ? "Checked by hand for this provider." : "Worked out from the provider's address."} Check calls each one that costs nothing; chat is never called here.
        </p>
        <Button disabled={checking} onClick={() => void check()} size="sm" variant="outline"><RefreshCwIcon className={cn(checking && "motion-safe:animate-spin")} /> {checking ? "Checking…" : "Check all"}</Button>
      </div>
      {!list ? (
        <p className="text-muted-foreground text-sm motion-safe:animate-pulse">Loading…</p>
      ) : (
        <ul className="flex flex-col divide-y rounded-xl border">
          {list.map((e) => (
            <li className="grid gap-x-4 gap-y-1 px-4 py-3 sm:grid-cols-[6.5rem_minmax(0,1fr)_auto]" key={e.id}>
              <span className="flex items-start gap-1.5 pt-0.5">
                <Pill tone={e.kind === "chat" ? "brand" : e.kind === "balance" || e.kind === "pricing" ? "ok" : "muted"}>{KIND_LABEL[e.kind]}</Pill>
              </span>
              <div className="flex min-w-0 flex-col gap-0.5">
                <span className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="font-medium">{e.label}</span>
                  {e.source === "yours" && <Pill tone="brand">Yours</Pill>}
                  {e.source === "derived" && <Pill tone="muted">Derived</Pill>}
                  {e.auth && <span className="text-muted-foreground text-xs">uses your key</span>}
                </span>
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="shrink-0 font-mono text-[10px] text-muted-foreground">{e.method}</span>
                  <span className="truncate font-mono text-xs">{e.url}</span>
                  <button aria-label="Copy address" className="shrink-0 text-muted-foreground hover:text-foreground" onClick={() => void copy(e.url)} type="button">{copied === e.url ? <CheckIcon className="size-3.5" /> : <CopyIcon className="size-3.5" />}</button>
                  {e.method === "GET" && !e.auth && <a aria-label="Open" className="shrink-0 text-muted-foreground hover:text-foreground" href={e.url} rel="noreferrer" target="_blank"><ExternalLinkIcon className="size-3.5" /></a>}
                </span>
                {e.purpose && <span className="text-muted-foreground text-xs">{e.purpose}</span>}
              </div>
              <div className="flex items-center gap-2 text-xs sm:justify-end">
                {!e.checkable ? (
                  <span className="text-muted-foreground" title="A real call would cost money; its health shows under Overview">Used by chats</span>
                ) : e.last_check ? (
                  <span className="flex flex-col items-end gap-0.5">
                    <Pill tone={e.last_check.ok ? "ok" : "bad"}>{e.last_check.ok ? "OK" : e.last_check.status ? `HTTP ${e.last_check.status}` : "Failed"} · {e.last_check.ms} ms</Pill>
                    <span className="text-muted-foreground">{e.last_check.note} · {ago(e.last_check.at)}</span>
                  </span>
                ) : (
                  <span className="text-muted-foreground">Not checked yet</span>
                )}
                {e.source === "yours" && <Button aria-label={`Remove ${e.label}`} onClick={() => void patch({ endpoints: own.filter((o) => o.id !== e.id) }, "Endpoint removed")} size="icon-sm" variant="ghost"><Trash2Icon /></Button>}
              </div>
            </li>
          ))}
          {adding && (
            <li className="flex flex-col gap-2 bg-muted/30 px-4 py-3">
              <div className="flex flex-wrap gap-2">
                <select aria-label="Kind" className="h-9 rounded-md border bg-background px-2 text-sm" onChange={(e) => setAdding({ ...adding, kind: e.target.value as EndpointKind })} value={adding.kind}>
                  {Object.entries(KIND_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
                <select aria-label="Method" className="h-9 rounded-md border bg-background px-2 text-sm" onChange={(e) => setAdding({ ...adding, method: e.target.value as "GET" | "POST" })} value={adding.method}><option>GET</option><option>POST</option></select>
                <Input aria-label="Name" className="sm:w-48" onChange={(e) => setAdding({ ...adding, label: e.target.value })} placeholder="Name" value={adding.label} />
                <Input aria-label="Address" className="min-w-0 flex-1 font-mono text-xs" onChange={(e) => setAdding({ ...adding, url: e.target.value })} placeholder="https://…" value={adding.url} />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Input aria-label="What it is for" className="min-w-0 flex-1" onChange={(e) => setAdding({ ...adding, purpose: e.target.value })} placeholder="What it is for (optional)" value={adding.purpose} />
                <label className="flex items-center gap-2 text-sm"><Switch checked={adding.auth} onCheckedChange={(auth) => setAdding({ ...adding, auth })} /> Send the key</label>
                <Button disabled={!adding.url.trim()} onClick={async () => { if (await patch({ endpoints: [...own, adding] }, "Endpoint added")) setAdding(null); }} size="sm">Add</Button>
                <Button onClick={() => setAdding(null)} size="sm" variant="ghost">Cancel</Button>
              </div>
            </li>
          )}
        </ul>
      )}
      {!adding && <Button className="self-start" onClick={() => setAdding({ label: "", url: "", method: "GET", kind: "other", purpose: "", auth: false })} size="sm" variant="outline"><PlusIcon /> Register an endpoint</Button>}
    </div>
  );
}

/** A provider with no prices of its own (a flat subscription): what its models cost at the public list price. */
function EstimatedPrices({ pricing }: { pricing?: PricingNow }) {
  const rows = Object.entries(pricing?.models ?? {}).filter(([model]) => pricing?.estimates?.[model]);
  if (!rows.length) return <p className="rounded-xl border border-dashed px-4 py-6 text-center text-muted-foreground text-sm">Prices appear once the model list loads. Refresh from source, or Edit to enter them.</p>;
  return (
    <div className="overflow-x-auto rounded-xl border">
      <p className="border-b px-3 py-2 text-muted-foreground text-xs">No prices of its own, so costs are <span className="font-medium text-foreground">estimates</span>: the same tokens at the public list price (OpenRouter catalogue). Edit to enter the real ones.</p>
      <table className="w-full text-sm">
        <tbody>
          {rows.slice(0, 100).map(([model, price]) => (
            <tr className="border-t first:border-t-0" key={model}>
              <td className="px-3 py-2 font-mono text-xs">{model}</td>
              <td className="px-3 py-2 text-end text-xs tabular-nums">{formatPrice(price, true)}</td>
              <td className="px-3 py-2 text-end text-muted-foreground text-xs">{pricing?.estimates?.[model]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
