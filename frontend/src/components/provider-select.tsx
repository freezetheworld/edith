"use client";

// Pick an AI provider (and optionally a model) for an agent. Reusable on any screen:
//   const [choice, setChoice] = useState<ProviderChoice>({ providerId: null, model: "" });
//   <ProviderSelect value={choice} onChange={setChoice} />
// then send choice.providerId and choice.model with the request. Empty means "the default provider".

import Link from "next/link";
import { ProviderLogo } from "@/components/provider-logo";
import { ChoiceSelect } from "@/components/studio-ui";
import { Input } from "@/components/ui/input";
import { useProviders } from "@/hooks/use-providers";

export type ProviderChoice = { providerId: number | null; model: string };

const DEFAULT = "default";

export function ProviderSelect({ value, onChange, className, showModel = true }: { value: ProviderChoice; onChange: (next: ProviderChoice) => void; className?: string; showModel?: boolean }) {
  const { data: providers } = useProviders();
  if (providers && providers.length === 0) {
    return (
      <p className={className ?? "text-muted-foreground text-xs"}>
        No AI provider yet. <Link className="text-foreground underline" href="/settings/ai-providers">Add one in Settings</Link>.
      </p>
    );
  }
  const chosen = providers?.find((p) => p.id === value.providerId) ?? providers?.find((p) => p.is_default);
  const options = [
    { value: DEFAULT, label: chosen && value.providerId === null ? `Default (${chosen.name})` : "Default provider", icon: chosen && <ProviderLogo baseUrl={chosen.base_url} /> },
    ...(providers ?? []).filter((p) => !p.is_default).map((p) => ({ value: String(p.id), label: p.name, icon: <ProviderLogo baseUrl={p.base_url} /> })),
  ];
  return (
    <div className={className ?? "flex flex-col gap-2"}>
      <ChoiceSelect
        aria-label="AI provider"
        onValueChange={(next) => onChange({ providerId: next === DEFAULT ? null : Number(next), model: "" })}
        options={options}
        size="sm"
        value={value.providerId === null ? DEFAULT : String(value.providerId)}
      />
      {showModel && <Input aria-label="Model" onChange={(event) => onChange({ ...value, model: event.target.value })} placeholder={chosen?.default_model || "Model"} size="sm" value={value.model} />}
    </div>
  );
}
