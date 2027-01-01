"use client";

import { CheckIcon, ChevronsUpDownIcon, ClockIcon, PlusIcon, RefreshCwIcon, SearchIcon, SparklesIcon, Trash2Icon } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { ProviderLogo } from "@/components/provider-logo";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogFooter, DialogHeader, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { hostOf, type PriceSchedule, type Preset, PRESETS, type Provider, usesLogin } from "@/lib/providers";
import { cn } from "@/lib/utils";

// ---------- peak hours, shared with the details window ----------

export type PeakWindow = { days: string; from: string; to: string };
export type PeakState = { tz: string; windows: PeakWindow[]; off_pct: string; off_dates: string; models: string; charges: "price" | "quota" };

export const DAY_CHOICES = [
  { value: "mon-fri", label: "Mon–Fri" },
  { value: "mon-sun", label: "Every day" },
  { value: "sat-sun", label: "Sat–Sun" },
  { value: "mon-sat", label: "Mon–Sat" },
];

export const num = (text: string) => (text.trim() === "" || Number.isNaN(Number(text)) ? null : Number(text));
export const str = (n: number | null | undefined) => (n == null ? "" : String(n));

export function peakState(s: PriceSchedule | Record<string, never> | null | undefined): PeakState {
  const sched = s && "peak" in s ? s : null;
  return {
    tz: sched?.tz ?? "UTC",
    windows: sched?.peak?.length ? sched.peak.map((w) => ({ ...w })) : [{ days: "mon-fri", from: "09:00", to: "17:00" }],
    off_pct: sched ? str(Math.round((sched.off_peak_factor ?? 1) * 100)) : "50",
    off_dates: (sched?.off_peak_dates ?? []).join(", "),
    models: (sched?.models ?? []).join(", "),
    charges: sched?.charges ?? "price",
  };
}

export function schedule(state: PeakState): PriceSchedule {
  const pct = num(state.off_pct);
  return {
    tz: state.tz.trim() || "UTC",
    peak: state.windows.filter((w) => w.from && w.to),
    off_peak_factor: pct == null ? 1 : Math.min(Math.max(pct, 0), 100) / 100,
    off_peak_dates: state.off_dates.split(/[\s,]+/).map((d) => d.trim()).filter(Boolean),
    models: state.models.split(/[\s,]+/).map((m) => m.trim()).filter(Boolean),
    charges: state.charges,
  };
}

export function PeakEditor({ value, onChange }: { value: PeakState; onChange: (next: PeakState) => void }) {
  const set = (patch: Partial<PeakState>) => onChange({ ...value, ...patch });
  const update = (i: number, patch: Partial<PeakWindow>) => set({ windows: value.windows.map((w, j) => (j === i ? { ...w, ...patch } : w)) });
  return (
    <div className="flex flex-col gap-3">
      {value.windows.map((w, i) => (
        <div className="flex flex-wrap items-center gap-2" key={i}>
          <ClockIcon className="size-4 text-muted-foreground" />
          <select aria-label="Days" className="h-9 rounded-md border bg-background px-2 text-sm" onChange={(e) => update(i, { days: e.target.value })} value={w.days}>
            {DAY_CHOICES.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}
            {!DAY_CHOICES.some((d) => d.value === w.days) && <option value={w.days}>{w.days}</option>}
          </select>
          <Input aria-label="From" className="h-9 w-28" onChange={(e) => update(i, { from: e.target.value })} type="time" value={w.from} />
          <span className="text-muted-foreground text-sm">to</span>
          <Input aria-label="To" className="h-9 w-28" onChange={(e) => update(i, { to: e.target.value })} type="time" value={w.to} />
          {value.windows.length > 1 && <Button aria-label="Remove this window" onClick={() => set({ windows: value.windows.filter((_, j) => j !== i) })} size="icon-sm" variant="ghost"><Trash2Icon /></Button>}
        </div>
      ))}
      <Button className="self-start" onClick={() => set({ windows: [...value.windows, { days: "mon-fri", from: "09:00", to: "17:00" }] })} size="sm" variant="outline"><PlusIcon /> Add a peak window</Button>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="flex flex-col gap-1 text-xs"><span className="font-medium text-sm">Time zone</span><Input onChange={(e) => set({ tz: e.target.value })} value={value.tz} /><span className="text-muted-foreground">UTC, Asia/Shanghai…</span></label>
        <label className="flex flex-col gap-1 text-xs"><span className="font-medium text-sm">Off-peak price</span><Input inputMode="decimal" onChange={(e) => set({ off_pct: e.target.value })} value={value.off_pct} /><span className="text-muted-foreground">% of the peak rate</span></label>
        <label className="flex flex-col gap-1 text-xs"><span className="font-medium text-sm">What changes</span>
          <select className="h-9 rounded-md border bg-background px-2 text-sm" onChange={(e) => set({ charges: e.target.value as "price" | "quota" })} value={value.charges}>
            <option value="price">The price per token</option>
            <option value="quota">The plan&apos;s credits used</option>
          </select>
          <span className="text-muted-foreground">Subscriptions like Z.ai&apos;s change credits</span></label>
        <label className="flex flex-col gap-1 text-xs sm:col-span-2"><span className="font-medium text-sm">Only these models</span><Input className="font-mono text-xs" onChange={(e) => set({ models: e.target.value })} placeholder="every model" value={value.models} /><span className="text-muted-foreground">Comma-separated ids, for providers where only some models have peak hours</span></label>
        <label className="flex flex-col gap-1 text-xs"><span className="font-medium text-sm">Off-peak days</span><Input onChange={(e) => set({ off_dates: e.target.value })} placeholder="2026-12-25" value={value.off_dates} /><span className="text-muted-foreground">Holidays, YYYY-MM-DD</span></label>
      </div>
    </div>
  );
}

// ---------- the Add step: choose a service, give it a key, done ----------

export function ProviderDialog({ open, onClose, onAdded }: { open: boolean; onClose: () => void; onAdded: (p: Provider) => void }) {
  return (
    <Dialog onOpenChange={(o) => !o && onClose()} open={open}>
      {open && <AddProvider onAdded={onAdded} onClose={onClose} />}
    </Dialog>
  );
}

function AddProvider({ onClose, onAdded }: { onClose: () => void; onAdded: (p: Provider) => void }) {
  const [preset, setPreset] = useState<Preset | null>(null);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [makeDefault, setMakeDefault] = useState(false);
  const [saving, setSaving] = useState(false);
  const login = usesLogin(baseUrl);

  const pick = (p: Preset) => {
    setPreset(p);
    setName(p.id === "custom" ? "" : p.name);
    setBaseUrl(p.base_url);
    setModel(p.default_model);
  };

  const add = async () => {
    setSaving(true);
    try {
      const made = await api<Provider>("/providers", {
        method: "POST",
        body: {
          name, base_url: baseUrl, api_key: key, default_model: model, is_default: makeDefault, plan: "free",
          model_prices: preset?.prices ?? {}, price_schedule: preset?.schedule ?? {},
        },
      });
      notify(`${made.name} added`);
      // Look the real prices up straight away; the details window shows what was found and where from.
      void api(`/providers/${made.id}/refresh-prices`, { method: "POST" }).catch(() => undefined);
      onAdded(made);
    } catch (error) {
      fail(error, "Could not add the provider");
    } finally {
      setSaving(false);
    }
  };

  return (
    <DialogPopup className="bg-background sm:h-[min(88vh,44rem)] sm:max-w-4xl">
      <DialogHeader>
        <DialogTitle>Add a provider</DialogTitle>
      </DialogHeader>
      <div className="grid min-h-0 flex-1 md:grid-cols-[19rem_minmax(0,1fr)]">
        <PresetList onPick={pick} selected={preset?.id ?? null} />
        <div className="flex min-h-0 flex-col overflow-y-auto px-6 pb-4">
          {!preset ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 text-center text-muted-foreground text-sm">
              <SparklesIcon className="size-5" />
              <p>Choose a service. Prices, peak hours and endpoints are filled in for you where the service publishes them.</p>
            </div>
          ) : (
            <div className="flex flex-col gap-5">
              <div className="flex items-center gap-3">
                <span className="flex size-11 items-center justify-center rounded-xl border bg-background"><ProviderLogo baseUrl={baseUrl} className="size-6" /></span>
                <div className="min-w-0">
                  <p className="font-medium">{name || "Your provider"}</p>
                  <p className="truncate text-muted-foreground text-xs">{baseUrl ? hostOf(baseUrl) : "Enter its address below"}</p>
                </div>
              </div>
              <Row label="Name"><Input onChange={(e) => setName(e.target.value)} value={name} /></Row>
              <Row hint="Any service with OpenAI-style chat completions." label="Address"><Input onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.example.com/v1" value={baseUrl} /></Row>
              {login ? (
                <p className="rounded-lg bg-muted/50 px-3 py-2 text-muted-foreground text-xs">Uses your OpenCode account. Add it, then press <b>Sign in</b> on its card.</p>
              ) : (
                <Row hint="Stored encrypted on this machine. You can add more keys or accounts later." label="API key">
                  <Input autoComplete="off" onChange={(e) => setKey(e.target.value)} placeholder={preset.needsKey ? "Paste the key" : "Not needed"} type="password" value={key} />
                </Row>
              )}
              <Row label="Default model"><ModelCombobox apiKey={key} baseUrl={baseUrl} onChange={setModel} value={model} /></Row>
              <label className="flex items-center gap-2.5 text-sm"><Switch checked={makeDefault} onCheckedChange={setMakeDefault} /> Use as the default provider</label>
              {(preset.prices || preset.schedule) && (
                <p className="text-muted-foreground text-xs">Comes with {preset.prices ? `${Object.keys(preset.prices).length} model prices` : ""}{preset.prices && preset.schedule ? " and " : ""}{preset.schedule ? "peak hours" : ""}; they are checked against the provider once it is added.</p>
              )}
            </div>
          )}
        </div>
      </div>
      <DialogFooter>
        <Button onClick={onClose} variant="outline">Cancel</Button>
        <Button disabled={!preset || !name.trim() || !baseUrl.trim() || saving || (preset.needsKey && !login && !key.trim())} onClick={() => void add()}>
          {saving ? "Adding…" : "Add and open details"}
        </Button>
      </DialogFooter>
    </DialogPopup>
  );
}

function Row({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="grid gap-1.5 text-sm sm:grid-cols-[8rem_minmax(0,1fr)] sm:items-start sm:gap-4">
      <span className="pt-2 font-medium text-muted-foreground">{label}</span>
      <span className="flex min-w-0 flex-col gap-1">{children}{hint && <span className="text-muted-foreground text-xs">{hint}</span>}</span>
    </label>
  );
}

/** Every service we know, searchable by name or address. Arrow keys move, Enter picks. */
export function PresetList({ selected, onPick }: { selected: string | null; onPick: (p: Preset) => void }) {
  const [q, setQ] = useState("");
  const [cursor, setCursor] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);
  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    const all = PRESETS.filter((p) => !t || p.name.toLowerCase().includes(t) || p.base_url.toLowerCase().includes(t) || p.id.includes(t));
    return [...all.filter((p) => p.id !== "custom").sort((a, b) => a.name.localeCompare(b.name)), ...all.filter((p) => p.id === "custom")];
  }, [q]);
  const move = (to: number) => {
    setCursor(to);
    listRef.current?.querySelector<HTMLElement>(`[data-index="${to}"]`)?.scrollIntoView({ block: "nearest" });
  };
  const tag = (p: Preset) => (usesLogin(p.base_url) ? "Sign in" : !p.needsKey ? "No key" : p.schedule ? "Peak hours" : p.prices ? "Prices" : "");
  return (
    <div className="flex min-h-0 flex-col border-b md:border-e md:border-b-0">
      <div className="relative px-4 pb-3">
        <SearchIcon className="pointer-events-none absolute start-6.5 top-2.5 size-4 text-muted-foreground" />
        <Input
          aria-label="Search providers"
          autoFocus
          className="ps-8"
          onChange={(e) => { setQ(e.target.value); setCursor(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); move(Math.min(cursor + 1, shown.length - 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); move(Math.max(cursor - 1, 0)); }
            if (e.key === "Enter" && shown[cursor]) { e.preventDefault(); onPick(shown[cursor]); }
          }}
          placeholder={`Search ${PRESETS.length - 1} services`}
          value={q}
        />
      </div>
      <ul aria-label="Providers" className="max-h-60 min-h-0 flex-1 overflow-y-auto px-2 pb-3 md:max-h-none" ref={listRef} role="listbox">
        {shown.map((p, i) => (
          <li key={p.id}>
            <button
              aria-selected={selected === p.id}
              className={cn("flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-start outline-none focus-visible:ring-2 focus-visible:ring-ring", i === cursor && "bg-accent", selected === p.id && "bg-brand/10")}
              data-index={i}
              onClick={() => onPick(p)}
              onMouseEnter={() => setCursor(i)}
              role="option"
              type="button"
            >
              <span className="flex size-7 shrink-0 items-center justify-center rounded-md border bg-background"><ProviderLogo baseUrl={p.base_url} className="size-4" /></span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-sm">{p.name}</span>
                <span className="truncate text-muted-foreground text-xs">{p.id === "custom" ? "Any OpenAI-compatible address" : hostOf(p.base_url)}</span>
              </span>
              {tag(p) && <span className="shrink-0 rounded-full bg-muted px-1.5 py-px text-[10px] text-muted-foreground">{tag(p)}</span>}
              {selected === p.id && <CheckIcon className="size-4 shrink-0 text-brand" />}
            </button>
          </li>
        ))}
        {shown.length === 0 && <li className="px-3 py-6 text-center text-muted-foreground text-xs">No service matches “{q}”. Pick <b>Other</b> to enter any address.</li>}
      </ul>
    </div>
  );
}

/** A model field you pick from, not type into: it lists what the address and key offer, filtered as you type. */
export function ModelCombobox({ value, onChange, baseUrl, apiKey, providerId }: { value: string; onChange: (value: string) => void; baseUrl: string; apiKey: string; providerId?: number }) {
  const [models, setModels] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);

  const load = async () => {
    if (!baseUrl.trim()) return setError("Enter the API address first.");
    setLoading(true);
    setError(null);
    try {
      setModels(await api<string[]>("/providers/probe-models", { method: "POST", body: { base_url: baseUrl, api_key: apiKey, provider_id: providerId ?? null } }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load models.");
    } finally {
      setLoading(false);
    }
  };
  const shown = (models ?? []).filter((m) => m.toLowerCase().includes(value.trim().toLowerCase()) || models?.includes(value));
  return (
    <div className="relative" onBlur={(e) => { if (!wrap.current?.contains(e.relatedTarget as Node)) setOpen(false); }} ref={wrap}>
      <div className="flex gap-1.5">
        <Input
          aria-label="Default model"
          autoComplete="off"
          onChange={(e) => { onChange(e.target.value); setOpen(true); }}
          onFocus={() => { setOpen(true); if (models === null && !loading) void load(); }}
          placeholder={loading ? "Loading models…" : "Choose a model"}
          value={value}
        />
        <Button aria-label="Reload models" onClick={() => void load()} size="icon" type="button" variant="outline">
          {loading ? <RefreshCwIcon className="motion-safe:animate-spin" /> : <ChevronsUpDownIcon />}
        </Button>
      </div>
      {open && (models !== null || error) && (
        <ul className="absolute inset-x-0 top-full z-30 mt-1 max-h-56 overflow-y-auto rounded-xl bg-popover p-1 shadow-lg ring-1 ring-border" role="listbox">
          {error && <li className="px-3 py-2 text-muted-foreground text-xs">{error} You can still type the model name.</li>}
          {models && shown.length === 0 && <li className="px-3 py-2 text-muted-foreground text-xs">No match. The name you typed will be used as it is.</li>}
          {shown.map((m) => (
            <li key={m}>
              <button aria-selected={m === value} className="w-full rounded-lg px-3 py-1.5 text-start text-sm outline-none hover:bg-accent focus-visible:bg-accent" onClick={() => { onChange(m); setOpen(false); }} onMouseDown={(e) => e.preventDefault()} role="option" type="button">
                {m}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
