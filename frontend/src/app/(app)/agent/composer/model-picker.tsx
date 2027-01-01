"use client";

// The model chip's popup: a two-pane picker.
//   Left  - Auto, then every provider in one tidy list (a status dot and its first-word time), with search.
//   Right - what you are looking at: the provider's details (status, speed, reliability, account) and its models.
// Looking at a provider never changes anything; choosing a model (or "Use default") does.
// The Auto switch (top bar, and on the Auto pane): on = every message goes to the fastest working provider and moves on
// when one fails. Off = the chat stays on the model you chose, even when it is down: the error shows in the chat instead.

import { ArrowRightIcon, CheckIcon, GaugeIcon, KeyRoundIcon, SearchIcon, ShieldAlertIcon, ZapIcon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { ProviderLogo } from "@/components/provider-logo";
import type { ProviderChoice } from "@/components/provider-select";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Popover, PopoverPopup, PopoverTrigger } from "@/components/ui/popover";
import { Switch } from "@/components/ui/switch";
import { useApi } from "@/hooks/use-api";
import { useProviderModels } from "@/hooks/use-provider-models";
import { useProviders } from "@/hooks/use-providers";
import { api } from "@/lib/api";
import { type ListedPrices, modelPriceNow, PeakBadge, PricingLine } from "@/components/provider-pricing";
import { ERROR_KIND, hostOf, type Provider, type ProviderSpeed, SPEED_TIER, type SpeedData, type SpeedTier, seconds } from "@/lib/providers";
import { cn } from "@/lib/utils";

const DOT: Record<SpeedTier, string> = { fast: "bg-success", ok: "bg-info", slow: "bg-warning", down: "bg-destructive", unknown: "bg-muted-foreground/40" };
const TEXT: Record<SpeedTier, string> = { fast: "text-success-foreground", ok: "text-info-foreground", slow: "text-warning-foreground", down: "text-destructive-foreground", unknown: "text-muted-foreground" };

const AUTO = "auto";
const WARN = "text-warning-foreground";
const minutesLeft = (until: string | null) => (until ? Math.max(1, Math.ceil((Date.parse(until) - Date.now()) / 60000)) : 0);

export type Answering = { provider: string; model: string; running: boolean; trains?: boolean };

export function ModelPicker({ value, onChange, chip, answering, open: controlledOpen, onOpenChange, sessionId }: { value: ProviderChoice; onChange: (next: ProviderChoice) => void; chip: string; answering?: Answering; open?: boolean; onOpenChange?: (open: boolean) => void; sessionId?: number }) {
  const { data: providers } = useProviders();
  const models = useProviderModels();
  const [ownOpen, setOwnOpen] = useState(false);
  const open = controlledOpen ?? ownOpen;
  // Read once for the chip; refreshed every 15 s only while the picker is open (the navbar keeps its own slow poll).
  const speed = useApi<SpeedData>(`/providers/speed${sessionId ? `?session_id=${sessionId}` : ""}`, { pollMs: open ? 15000 : undefined });
  const setOpen = (next: boolean) => {
    setOwnOpen(next);
    onOpenChange?.(next);
  };
  const [query, setQuery] = useState("");
  const [looking, setLooking] = useState<number | typeof AUTO | null>(null); // what the right pane shows
  const [filter, setFilter] = useState("");
  const [hideFlagged, setHideFlagged] = useState(false);
  const [measuring, setMeasuring] = useState(false);

  if (!providers || providers.length === 0) {
    return (
      <Link className={chip} href="/settings/ai-providers">
        Add a model
      </Link>
    );
  }

  const stat = (id: number) => speed.data?.providers.find((s) => s.provider_id === id);
  const order = speed.data?.order ?? [];
  const rank = (p: Provider) => (order.indexOf(p.id) === -1 ? 999 : order.indexOf(p.id));
  const ready = providers.filter((p) => stat(p.id)?.selectable !== false).sort((a, b) => rank(a) - rank(b));
  const locked = providers.filter((p) => stat(p.id)?.selectable === false);
  const best = providers.find((p) => p.id === order[0]);
  const pinned = value.providerId !== null ? providers.find((p) => p.id === value.providerId) : undefined;
  const q = query.trim().toLowerCase();

  // In Auto the chip names who will answer next (while a reply is running, who is answering now), not the last reply's
  // provider; the caption under that reply already says who produced it.
  const autoNow = answering?.running ? answering : best ? { provider: best.name, model: best.default_model, running: false } : undefined;
  const label = pinned ? value.model || pinned.default_model || pinned.name : `Auto${autoNow ? ` · ${autoNow.provider} · ${autoNow.model}` : ""}`;
  const labelTier = (pinned ? stat(pinned.id) : best ? stat(best.id) : undefined)?.tier;

  const view: number | typeof AUTO = looking ?? (pinned ? pinned.id : AUTO);
  const viewed = view === AUTO ? undefined : providers.find((p) => p.id === view);

  const choose = (next: ProviderChoice) => {
    onChange(next);
    setOpen(false);
    setQuery("");
    setFilter("");
    setLooking(null);
  };
  const pick = (p: Provider, model: string) => choose({ providerId: p.id, model: model === p.default_model ? "" : model });
  // Auto off without choosing a model: stay on whoever answered last, else whoever Auto would use next.
  const setAuto = (on: boolean) => {
    if (on) return choose({ providerId: null, model: "" });
    const last = answering ? providers.find((p) => p.name === answering.provider) : undefined;
    const target = last ?? best ?? ready[0];
    if (!target) return;
    onChange({ providerId: target.id, model: last && answering?.model && answering.model !== target.default_model ? answering.model : "" });
    setLooking(target.id);
  };
  const autoSwitch = (
    <label className="flex shrink-0 cursor-pointer items-center gap-2 font-medium text-xs">
      <ZapIcon className={cn("size-3.5", pinned ? "text-muted-foreground" : "text-brand")} />
      Auto
      <Switch aria-label="Auto: switch to the next working model when one fails" checked={!pinned} className="data-checked:bg-brand" onCheckedChange={setAuto} />
    </label>
  );

  const measure = async () => {
    setMeasuring(true);
    try {
      await api("/providers/benchmark", { method: "POST" });
      speed.reload();
      notify("Speed measured");
    } catch (error) {
      fail(error, "Could not measure speed");
    } finally {
      setMeasuring(false);
    }
  };

  const matches = (p: Provider) => !q || p.name.toLowerCase().includes(q) || (models.data?.[String(p.id)]?.models ?? []).some((m) => m.toLowerCase().includes(q));

  const item = (p: Provider) => {
    const st = stat(p.id);
    const tier: SpeedTier = st?.tier ?? "unknown";
    const active = view === p.id;
    return (
      <button
        aria-current={active}
        className={cn("flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-start text-sm outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", active && "bg-accent")}
        key={p.id}
        onClick={() => { setLooking(p.id); setFilter(""); }}
        type="button"
      >
        <ProviderLogo baseUrl={p.base_url} className="size-4 shrink-0" />
        <span className="min-w-0 flex-1 truncate">{p.name}</span>
        <PeakBadge className="px-1" compact pricing={p.pricing_now} />
        {pinned?.id === p.id && <CheckIcon className="size-3.5 shrink-0 text-brand" />}
        {(p.data_use || (p.data_use_models && models.data?.[String(p.id)]?.flagged?.[p.default_model])) && <ShieldAlertIcon aria-label="May train on your prompts" className={cn("size-3.5 shrink-0", WARN)} />}
        {st?.ttft_ms != null && tier !== "down" && <span className="shrink-0 text-muted-foreground text-xs tabular-nums">{seconds(st.ttft_ms)}</span>}
        <span aria-label={SPEED_TIER[tier].label} className={cn("size-2 shrink-0 rounded-full", DOT[tier])} role="img" />
      </button>
    );
  };

  return (
    <Popover onOpenChange={(o) => { setOpen(o); if (!o) { setQuery(""); setFilter(""); setLooking(null); } }} open={open}>
      <PopoverTrigger aria-label={`Model: ${label}`} className={cn(chip, !pinned && "max-w-[18rem]")} title={label}>
        {pinned ? <ProviderLogo baseUrl={pinned.base_url} className="size-3.5" /> : <ZapIcon className="size-3.5" />}
        <span className="hidden truncate @md:inline">{label}</span>
        {(pinned ? pinned.data_use || (pinned.data_use_models && models.data?.[String(pinned.id)]?.flagged?.[value.model || pinned.default_model]) : answering?.trains) && <ShieldAlertIcon aria-label="May train on your prompts" className={cn("size-3.5 shrink-0", WARN)} />}
        {labelTier && labelTier !== "unknown" && <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", DOT[labelTier], !pinned && answering?.running && "motion-safe:animate-pulse")} />}
      </PopoverTrigger>
      <PopoverPopup align="start" className="w-[46rem] max-w-[calc(100vw-2rem)] p-0" side="top" viewportClassName="px-2 py-2">
        <div className="flex items-center gap-3 border-b px-4 py-2 text-xs">
          <p className="min-w-0 flex-1">
            {pinned ? (
              <>
                Pinned to <span className="font-medium">{pinned.name}</span>
                {(value.model || pinned.default_model) && <span className="text-muted-foreground"> · {value.model || pinned.default_model}</span>}.{" "}
                <span className="text-muted-foreground">Stays on it even when it is down; turn Auto on to switch to the next working model.</span>
              </>
            ) : (
              <>
                <span className="font-medium">Auto is on.</span>{" "}
                <span className="text-muted-foreground">Choosing a model turns it off and keeps this chat on that model.</span>
              </>
            )}
          </p>
          {autoSwitch}
        </div>
        <div className="flex h-[27rem]">
          {/* left: choose what to look at */}
          <div className="flex w-60 shrink-0 flex-col border-e">
            <div className="flex items-center gap-2 border-b px-3 py-2.5">
              <SearchIcon className="size-4 shrink-0 text-muted-foreground" />
              <input aria-label="Search providers and models" autoFocus className="min-w-0 flex-1 bg-transparent text-sm outline-none" onChange={(e) => setQuery(e.target.value)} placeholder="Search" value={query} />
            </div>
            <div className="flex-1 overflow-y-auto p-1.5" ref={(el) => { if (el) el.scrollTop = 0; }}>
              {!q && (
                <button
                  aria-current={view === AUTO}
                  className={cn("mb-1.5 flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-start text-sm outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", view === AUTO && "bg-accent")}
                  onClick={() => setLooking(AUTO)}
                  type="button"
                >
                  <ZapIcon className="size-4 shrink-0 text-brand" />
                  <span className="flex-1 font-medium">Auto</span>
                </button>
              )}
              <p className="px-2.5 pt-1 pb-1 font-medium text-muted-foreground text-xs">Providers</p>
              {ready.filter(matches).map(item)}
              {q && !providers.some(matches) && <p className="px-2.5 py-4 text-muted-foreground text-sm">Nothing matches “{query}”.</p>}
              {!q && locked.length > 0 && (
                <>
                  <p className="px-2.5 pt-3 pb-1 font-medium text-muted-foreground text-xs">Needs setup</p>
                  {locked.map((p) => (
                    <Link className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-muted-foreground text-sm hover:bg-accent" href="/settings/ai-providers" key={p.id}>
                      <KeyRoundIcon className="size-4 shrink-0 opacity-60" />
                      <span className="truncate">{p.name}</span>
                    </Link>
                  ))}
                </>
              )}
            </div>
            <div className="border-t p-2">
              <Button className="w-full" disabled={measuring} onClick={() => void measure()} size="sm" type="button" variant="outline">
                <GaugeIcon /> {measuring ? "Measuring…" : "Measure speed"}
              </Button>
            </div>
          </div>

          {/* right: details */}
          <div className="flex min-w-0 flex-1 flex-col">
            {viewed ? (
              <ProviderDetail
                filter={filter}
                hideFlagged={hideFlagged}
                onHideFlagged={setHideFlagged}
                list={models.data?.[String(viewed.id)]}
                onFilter={setFilter}
                onPick={(m) => pick(viewed, m)}
                p={viewed}
                query={q}
                selectedModel={pinned?.id === viewed.id ? value.model || viewed.default_model : ""}
                st={stat(viewed.id)}
              />
            ) : (
              <AutoDetail answering={answering} best={best} mode={speed.data?.mode} order={order} providers={providers} stat={stat} />
            )}
          </div>
        </div>
      </PopoverPopup>
    </Popover>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border px-3 py-2">
      <p className="text-muted-foreground text-xs">{label}</p>
      <p className="font-medium text-sm tabular-nums">{value}</p>
      {hint && <p className="text-muted-foreground text-[11px]">{hint}</p>}
    </div>
  );
}

function ProviderDetail({ p, st, list, selectedModel, filter, onFilter, onPick, query, hideFlagged, onHideFlagged }: {
  p: Provider;
  st?: ProviderSpeed;
  hideFlagged: boolean;
  onHideFlagged: (v: boolean) => void;
  list?: { models: string[]; error: string | null; flagged?: Record<string, string> } & ListedPrices;
  selectedModel: string;
  filter: string;
  onFilter: (v: string) => void;
  onPick: (model: string) => void;
  query: string;
}) {
  const tier: SpeedTier = st?.tier ?? "unknown";
  const cooling = tier === "down";
  const f = (filter || query).trim().toLowerCase();
  const flagged = list?.flagged ?? {};
  const flaggedCount = Object.keys(flagged).length;
  const shown = (list?.models ?? []).filter((m) => (!f || m.toLowerCase().includes(f)) && !(hideFlagged && flagged[m]));
  const account = p.auth === "login" ? (p.login?.signed_in ? `Signed in${p.login.email ? ` as ${p.login.email}` : ""}` : "Not signed in") : p.has_key ? `API key ending ${p.key_hint}` : "No key";
  return (
    <>
      <div className="flex items-start gap-3 border-b px-4 py-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg border bg-background">
          <ProviderLogo baseUrl={p.base_url} className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 font-medium text-sm">
            {p.name}
            <span className={cn("flex items-center gap-1.5 font-normal text-xs", TEXT[tier])}>
              <span className={cn("size-1.5 rounded-full", DOT[tier])} /> {SPEED_TIER[tier].label}
            </span>
          </p>
          <p className="truncate text-muted-foreground text-xs">
            {hostOf(p.base_url)} · {account}
            {(p.keys?.length ?? 0) > 1 && ` · ${p.keys!.length} keys${p.keys!.some((k) => k.resting_until) ? `, ${p.keys!.filter((k) => k.resting_until).length} resting` : ""}`}
          </p>
          <PricingLine className="mt-1" pricing={p.pricing_now} />
        </div>
        <Link className="shrink-0 text-muted-foreground text-xs underline hover:text-foreground" href="/settings/ai-providers">
          Manage
        </Link>
      </div>

      {(p.data_use || (p.data_use_models && flaggedCount > 0)) && (
        <div className="mx-4 mt-3 flex gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-xs">
          <ShieldAlertIcon className={cn("mt-px size-4 shrink-0", WARN)} />
          <p className="min-w-0">
            <span className="font-medium">{p.data_use ? "May use your prompts for training." : `${flaggedCount} model${flaggedCount === 1 ? "" : "s"} here may use your prompts for training.`}</span>{" "}
            {(p.data_use ?? p.data_use_models)?.note}{" "}
            <a className="underline" href={(p.data_use ?? p.data_use_models)?.source} rel="noreferrer" target="_blank">Terms</a>
          </p>
        </div>
      )}

      <div className="grid grid-cols-3 gap-2 px-4 pt-3">
        <Stat hint={st?.ttft_ms != null ? "until the first word" : undefined} label="First word" value={st?.ttft_ms != null ? seconds(st.ttft_ms) : "Not measured"} />
        <Stat hint={st?.tokens_per_s != null ? "tokens per second" : undefined} label="Speed" value={st?.tokens_per_s != null ? `${Math.round(st.tokens_per_s)} tok/s` : "–"} />
        <Stat hint={st ? `last ${st.samples} request${st.samples === 1 ? "" : "s"}` : undefined} label="Reliability" value={st?.success_rate != null ? `${Math.round(st.success_rate * 100)}% ok` : "–"} />
      </div>

      {cooling && (
        <p className="mx-4 mt-2 rounded-lg bg-destructive/10 px-3 py-2 text-destructive-foreground text-xs">
          Paused: {st?.last_error ? (ERROR_KIND[st.last_error.kind] ?? "failed") : "failed"}. Back in about {minutesLeft(st?.cooldown_until ?? null)} min. Auto skips it until then; if you choose it, the chat stays on it and shows the error.
        </p>
      )}

      <div className="mt-3 flex items-center justify-between gap-2 px-4">
        <p className="font-medium text-sm">Models{list ? <span className="ms-1.5 font-normal text-muted-foreground text-xs">{list.models.length}</span> : null}</p>
        {flaggedCount > 0 && !p.data_use && (
          <label className="flex items-center gap-1.5 text-muted-foreground text-xs">
            <input checked={hideFlagged} onChange={(e) => onHideFlagged(e.target.checked)} type="checkbox" /> Hide those
          </label>
        )}
        <input aria-label="Filter models" className="h-7 w-40 rounded-md border bg-transparent px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring" onChange={(e) => onFilter(e.target.value)} placeholder="Filter" value={filter} />
      </div>
      <div className="mt-1.5 min-h-0 flex-1 overflow-y-auto px-2 pb-2" role="listbox">
        {p.default_model && (
          <ModelRow current={selectedModel === p.default_model} label={p.default_model} note="Default" onClick={() => onPick(p.default_model)} peak={p.pricing_now?.applies_to?.length ? <PeakBadge model={p.default_model} pricing={p.pricing_now} /> : undefined} price={modelPriceNow(p.pricing_now, p.default_model, list)} warn={p.data_use?.note ?? flagged[p.default_model]} />
        )}
        {!list && <p className="px-2 py-2 text-muted-foreground text-xs motion-safe:animate-pulse">Loading models…</p>}
        {list?.error && <p className="px-2 py-2 text-muted-foreground text-xs">This provider doesn’t list its models. Use the default, or type a name in Settings.</p>}
        {shown.filter((m) => m !== p.default_model).map((m) => (
          <ModelRow current={selectedModel === m} key={m} label={m} onClick={() => onPick(m)} peak={p.pricing_now?.applies_to?.length ? <PeakBadge model={m} pricing={p.pricing_now} /> : undefined} price={modelPriceNow(p.pricing_now, m, list)} warn={p.data_use?.note ?? flagged[m]} />
        ))}
        {list && shown.length === 0 && <p className="px-2 py-2 text-muted-foreground text-xs">No model matches.</p>}
      </div>
    </>
  );
}

function ModelRow({ label, note, current, onClick, warn, price, peak }: { label: string; note?: string; current: boolean; onClick: () => void; warn?: string; price?: string; peak?: React.ReactNode }) {
  return (
    <button aria-selected={current} className={cn("flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-start outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", current && "bg-brand/5")} onClick={onClick} role="option" type="button">
      <span className="min-w-0 flex-1 truncate font-mono text-xs">{label}</span>
      {peak}
      {price && <span className="shrink-0 text-[10px] text-muted-foreground tabular-nums" title="Price per million tokens right now">{price}</span>}
      {warn && <ShieldAlertIcon aria-label="May train on your prompts" className={cn("size-3.5 shrink-0", WARN)}><title>{warn}</title></ShieldAlertIcon>}
      {note && <span className="shrink-0 rounded-full bg-muted px-1.5 py-px text-[10px] text-muted-foreground">{note}</span>}
      {current && <CheckIcon className="size-3.5 shrink-0 text-brand" />}
    </button>
  );
}

function AutoDetail({ answering, best, mode, order, providers, stat }: {
  answering?: Answering;
  best?: Provider;
  mode?: "speed" | "order";
  order: number[];
  providers: Provider[];
  stat: (id: number) => ProviderSpeed | undefined;
}) {
  const bestStat = best ? stat(best.id) : undefined;
  return (
    <>
      <div className="flex items-start gap-3 border-b px-4 py-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-brand/10 text-brand">
          <ZapIcon className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="font-medium text-sm">Auto</p>
          <p className="text-muted-foreground text-xs">
            Tries working providers in this order and moves on by itself if one fails: paid subscriptions before free ones, providers that may train on your prompts last, then {mode === "order" ? "your default first and list order after it" : "fastest first word first"}. Paused ones go to the end.
          </p>
        </div>
      </div>
      {answering && (
        <p className="mx-4 mt-3 rounded-lg border border-brand/40 bg-brand/5 px-3 py-2 text-sm">
          {answering.running ? "Answering now: " : "Last reply came from "}
          <span className="font-medium">{answering.provider}</span> · <span className="font-mono text-xs">{answering.model}</span>
        </p>
      )}
      {best && (
        <p className="mx-4 mt-2 rounded-lg border px-3 py-2 text-sm">
          Next message goes to <span className="font-medium">{best.name}</span>
          {bestStat?.ttft_ms != null && <span className="text-muted-foreground"> ({seconds(bestStat.ttft_ms)} to first word)</span>}.
        </p>
      )}
      <p className="mt-3 px-4 font-medium text-sm">Order Auto tries them</p>
      <ol className="mt-1.5 min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {order.map((id, i) => {
          const p = providers.find((x) => x.id === id);
          if (!p) return null;
          const st = stat(id);
          const tier: SpeedTier = st?.tier ?? "unknown";
          return (
            <li className="flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm" key={id}>
              <span className="w-4 text-end text-muted-foreground text-xs tabular-nums">{i + 1}</span>
              <ProviderLogo baseUrl={p.base_url} className="size-4 shrink-0" />
              <span className="min-w-0 flex-1 truncate">{p.name}</span>
              <span className="text-muted-foreground text-xs tabular-nums">{tier === "down" ? "paused" : st?.ttft_ms != null ? seconds(st.ttft_ms) : "–"}</span>
              <span className={cn("size-2 shrink-0 rounded-full", DOT[tier])} />
            </li>
          );
        })}
        {order.length === 0 && (
          <p className="px-2.5 py-2 text-muted-foreground text-xs">
            No provider is ready yet. <Link className="underline" href="/settings/ai-providers">Set one up <ArrowRightIcon className="inline size-3" /></Link>
          </p>
        )}
      </ol>
    </>
  );
}
