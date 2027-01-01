"use client";

import { ArrowRightIcon, GaugeIcon, KeyRoundIcon, PlusIcon, UserRoundIcon } from "lucide-react";
import { useState } from "react";
import { ProviderLogo } from "@/components/provider-logo";
import { PeakBadge, PricingLine } from "@/components/provider-pricing";
import { ConfirmDialog, EmptyState, StatusBadge } from "@/components/kit";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useProviders } from "@/hooks/use-providers";
import { api } from "@/lib/api";
import { useApi } from "@/hooks/use-api";
import { ERROR_KIND, formatPrice, hostOf, type Provider, type ProviderSpeed, SPEED_TIER, type SpeedData, seconds } from "@/lib/providers";
import { ProviderDetails } from "./provider-details";
import { ProviderDialog } from "./provider-dialog";

export function ProvidersView() {
  const providers = useProviders();
  const speed = useApi<SpeedData>("/providers/speed", { pollMs: 15000 });
  const [measuring, setMeasuring] = useState(false);
  const [adding, setAdding] = useState(false);
  const [viewing, setViewing] = useState<Provider | null>(null);
  const [removing, setRemoving] = useState<Provider | null>(null);

  // The API returns providers in creation order; this page shows the latest add first.
  const newestFirst = (list: Provider[]) => [...list].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id);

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

  const setMode = async (mode: "speed" | "order") => {
    try {
      await api("/providers/routing", { method: "PUT", body: { mode } });
      speed.reload();
    } catch (error) {
      fail(error);
    }
  };

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">AI providers</h2>
          <p className="max-w-xl text-muted-foreground text-sm">The models your agents run on. Jobs and any future agent screens pick from this list; the default is used when nothing else is chosen.</p>
        </div>
        <Button onClick={() => setAdding(true)}>
          <PlusIcon /> Add provider
        </Button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border bg-card px-5 py-4">
        <div className="flex flex-col gap-0.5">
          <span className="font-medium text-sm">Routing</span>
          <span className="max-w-xl text-muted-foreground text-xs">
            {speed.data?.mode === "order"
              ? "Paid subscriptions first (your default, then providers in the order they were added, oldest first), then free providers in the same order. One that runs out of usage sits out for a while, then comes back."
              : "Paid subscriptions first, fastest healthy one leading; free providers only when the paid ones are out of usage or down. One that runs out of usage or stops answering sits out for a while, then comes back."}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg border p-0.5" role="group" aria-label="Routing mode">
            <Button onClick={() => void setMode("speed")} size="xs" variant={speed.data?.mode !== "order" ? "default" : "ghost"}>
              Fastest first
            </Button>
            <Button onClick={() => void setMode("order")} size="xs" variant={speed.data?.mode === "order" ? "default" : "ghost"}>
              List order
            </Button>
          </div>
          <Button disabled={measuring} onClick={() => void measure()} size="sm" variant="outline">
            <GaugeIcon /> {measuring ? "Measuring…" : "Measure speed"}
          </Button>
        </div>
      </div>

      {providers.error && <LoadError message={providers.error} onRetry={providers.reload} title="Providers unavailable" />}
      {providers.loading && (
        <div className="grid gap-3.5 lg:grid-cols-2">
          <Skeleton className="h-56 rounded-2xl" />
          <Skeleton className="h-56 rounded-2xl" />
        </div>
      )}
      {providers.data?.length === 0 && (
        <EmptyState action={<Button onClick={() => setAdding(true)}>Add provider</Button>} description="Add a provider and its API key so agents have a model to run on." title="No providers yet" />
      )}

      {providers.data && providers.data.length > 0 && (
        <ul className="grid gap-3.5 lg:grid-cols-2">
          {newestFirst(providers.data).map((provider) => (
            <ProviderCard
              key={provider.id}
              onOpen={() => setViewing(provider)}
              place={speed.data?.order.indexOf(provider.id) ?? -1}
              provider={provider}
              speed={speed.data?.providers.find((x) => x.provider_id === provider.id)}
            />
          ))}
        </ul>
      )}

      <ProviderDialog
        onAdded={(provider) => {
          setAdding(false);
          providers.reload();
          setViewing(provider);
        }}
        onClose={() => setAdding(false)}
        open={adding}
      />
      <ProviderDetails
        initialTab={viewing?.auth === "login" && !viewing.login?.signed_in ? "keys" : "overview"}
        onChanged={providers.reload}
        onClose={() => setViewing(null)}
        onRemove={(provider) => {
          setViewing(null);
          setRemoving(provider);
        }}
        provider={viewing && (providers.data?.find((p) => p.id === viewing.id) ?? viewing)}
        speed={speed.data?.providers.find((x) => x.provider_id === viewing?.id)}
      />
      <ConfirmDialog
        confirmLabel="Remove provider"
        description="Jobs that used it will fall back to the default provider. The API key is deleted."
        destructive
        facts={removing ? [{ label: "Provider", value: removing.name }] : undefined}
        onConfirm={async () => {
          if (!removing) return;
          await api(`/providers/${removing.id}`, { method: "DELETE" });
          notify(`${removing.name} removed`);
          providers.reload();
        }}
        onOpenChange={(open) => !open && setRemoving(null)}
        open={removing !== null}
        title="Remove provider"
      />
    </section>
  );
}

/** Cell colours for the health rail down the left edge of a card, by speed tier tone. */
const RAIL: Record<string, string> = {
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-destructive",
  info: "bg-info",
  neutral: "bg-border",
};

function ProviderCard({ provider, speed, place, onOpen }: {
  provider: Provider;
  speed?: ProviderSpeed;
  place: number;
  onOpen: () => void;
}) {
  const sp = speed?.selectable ? speed : null;
  const tier = sp ? SPEED_TIER[sp.tier] : null;
  const models = Object.entries(provider.pricing_now?.models ?? {});
  const keys = provider.keys ?? [];
  const resting = keys.filter((key) => key.resting_until !== null);
  const signedIn = Boolean(provider.login?.signed_in);
  const account =
    provider.auth === "login"
      ? provider.login?.expired && !signedIn
        ? "Sign-in expired"
        : signedIn
          ? provider.login?.email || "Signed in"
          : "Not signed in"
      : keys.length > 1
        ? `${keys.length} keys`
        : provider.has_key
          ? `Key ending ${provider.key_hint}`
          : "No key saved";
  const unattended = provider.auth === "login" ? !signedIn : !provider.has_key;

  return (
    <li
      className="group relative flex cursor-pointer flex-col overflow-hidden rounded-2xl border bg-card transition-colors duration-200 hover:border-foreground/20"
      onClick={onOpen}
    >
      <span aria-hidden="true" className={`absolute inset-y-0 start-0 w-[2px] opacity-70 ${tier ? RAIL[tier.tone] : "bg-border"}`} />
      <div className="flex flex-col gap-4 p-5 ps-6">
        <div className="flex items-start gap-3.5">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-xl border bg-background">
            <ProviderLogo baseUrl={provider.base_url} className="size-6" />
          </span>
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
              <h3 className="font-heading font-semibold text-[15px] leading-tight tracking-tight">{provider.name}</h3>
              {provider.is_default && <StatusBadge dot={false} label="Default" size="sm" tone="info" />}
              {provider.plan === "paid" && <StatusBadge dot={false} hint="Tried before any free provider" label="Paid" size="sm" tone="success" />}
              <PeakBadge pricing={provider.pricing_now} />
            </div>
            <p className="truncate font-mono text-[11px] text-muted-foreground">{hostOf(provider.base_url)}</p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs">
          <span className={`inline-flex min-w-0 items-center gap-1.5 ${unattended ? "text-warning-foreground" : "text-muted-foreground"}`}>
            {provider.auth === "login" ? <UserRoundIcon className="size-3.5 shrink-0" /> : <KeyRoundIcon className="size-3.5 shrink-0" />}
            <span className="truncate">{account}</span>
          </span>
          {resting.length > 0 && (
            <StatusBadge
              dot={false}
              hint={`${resting.map((key) => key.label).join(", ")} ran out of usage. A key sits out for a while, then comes back.`}
              label={`${resting.length} resting`}
              size="sm"
              tone="warning"
            />
          )}
          {provider.data_use && <StatusBadge dot={false} hint={`${provider.data_use.note} Source: ${provider.data_use.source}`} label="May train on your prompts" size="sm" tone="warning" />}
          {!provider.data_use && provider.data_use_models && <StatusBadge dot={false} hint={`${provider.data_use_models.note} Source: ${provider.data_use_models.source}`} label="Free models may train" size="sm" tone="warning" />}
        </div>

        <div className="rounded-xl border bg-background/40">
          <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
            {tier ? (
              <StatusBadge
                hint={sp?.last_error ? `Last problem: ${ERROR_KIND[sp.last_error.kind] ?? sp.last_error.kind}` : `${sp?.samples ?? 0} calls measured`}
                label={tier.label}
                size="sm"
                tone={tier.tone}
              />
            ) : (
              <span className="text-muted-foreground text-xs">{speed ? "Too few calls to judge" : "Not measured yet"}</span>
            )}
            {place >= 0 && <span className="text-[11px] text-muted-foreground tabular-nums">tried #{place + 1}</span>}
          </div>
          {sp && (sp.ttft_ms != null || sp.tokens_per_s != null || sp.success_rate != null) ? (
            <div className="grid grid-cols-3 divide-x border-t">
              <Vital label="to first word" value={sp.ttft_ms != null ? seconds(sp.ttft_ms) : "—"} />
              <Vital label="tokens a second" value={sp.tokens_per_s != null ? String(Math.round(sp.tokens_per_s)) : "—"} />
              <Vital hint={sp.samples ? `${sp.samples} calls` : undefined} label="answered" value={sp.success_rate != null ? `${Math.round(sp.success_rate * 100)}%` : "—"} />
            </div>
          ) : (
            <p className="border-t px-3.5 py-2.5 text-muted-foreground text-xs">
              {sp ? "Calls are still too few to show numbers." : "Measure speed to compare providers."}
            </p>
          )}
          {sp && sp.tier === "down" && sp.last_error && (
            <p className="border-t px-3.5 py-2 text-warning-foreground text-xs">Sitting out: {ERROR_KIND[sp.last_error.kind] ?? "it stopped answering"}</p>
          )}
        </div>

        <div className="flex flex-col gap-1.5">
          {models.length > 0 && (
            <span className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
              {models.slice(0, 3).map(([model, price]) => (
                <span className="flex min-w-0 items-baseline gap-1.5" key={model}>
                  <span className="truncate font-mono text-foreground/80 text-xs">{model}</span>
                  <span className="text-muted-foreground text-xs" title={provider.pricing_now?.estimates?.[model] || "Provider's price"}>{formatPrice(price, Boolean(provider.pricing_now?.estimates?.[model]))}</span>
                </span>
              ))}
              {models.length > 3 && <span className="text-muted-foreground text-xs">+{models.length - 3} more</span>}
            </span>
          )}
          <span className="text-muted-foreground text-xs leading-relaxed">
            <PricingLine pricing={provider.pricing_now} />
          </span>
        </div>
      </div>

      <div className="mt-auto flex items-center justify-between gap-3 border-t px-5 ps-6 py-2.5">
        <span className="flex min-w-0 items-baseline gap-1.5 text-xs">
          {provider.default_model ? (
            <>
              <span className="text-muted-foreground">default</span>
              <span className="truncate font-mono text-[11px] text-foreground/80">{provider.default_model}</span>
            </>
          ) : (
            <span className="text-muted-foreground">No default model</span>
          )}
        </span>
        <Button
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          size="sm"
          variant="ghost"
        >
          Details
          <ArrowRightIcon className="transition-transform duration-200 group-hover:translate-x-0.5" />
        </Button>
      </div>
    </li>
  );
}

function Vital({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <span className="flex flex-col gap-1 px-3.5 py-2.5">
      <span className="font-medium text-[15px] leading-none tabular-nums tracking-tight">{value}</span>
      <span className="text-[11px] leading-tight text-muted-foreground">
        {label}
        {hint ? ` · ${hint}` : ""}
      </span>
    </span>
  );
}
