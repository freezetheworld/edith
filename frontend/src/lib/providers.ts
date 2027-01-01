// AI providers are shared: any screen that needs an agent picks one with <ProviderSelect> and sends providerId + model.

export type DataUse = { note: string; source: string };

export type Provider = {
  id: number;
  name: string;
  base_url: string;
  key_hint: string;
  has_key: boolean;
  /** "login" providers (OpenCode Go) sign in with an account; the rest use an API key. */
  auth?: "key" | "login";
  login?: { signed_in: boolean; expired: boolean; email: string };
  /** Every model of this provider may train on your prompts. */
  data_use?: DataUse | null;
  /** Only some models (usually the free ones) may. */
  data_use_models?: DataUse | null;
  default_model: string;
  is_default: boolean;
  /** "paid" subscriptions are tried first; "free" providers take over when the paid ones are out of usage or down. */
  plan: "paid" | "free";
  input_per_mtok: number | null;
  cached_input_per_mtok: number | null;
  output_per_mtok: number | null;
  /** Per-model overrides, e.g. {"glm-5.3": {"input": 1.4, "cached_input": 0.26, "output": 4.4}}. */
  model_prices: Record<string, { input?: number | null; cached_input?: number | null; output?: number | null; off_peak?: { input?: number; cached_input?: number; output?: number } }>;
  /** Time-of-day pricing (backend/app/providers/pricing.py). With one, the prices above are the peak prices. */
  price_schedule?: PriceSchedule | Record<string, never>;
  /** Endpoints the owner registered (see GET /providers/{id}/endpoints for the full list). */
  endpoints?: OwnEndpoint[];
  /** Where the saved prices came from, set by Refresh prices. */
  pricing_source?: { source?: string; url?: string; at?: string; estimate?: boolean; models?: number; peak_hours?: boolean };
  /** Every key or account on this provider, main first. Never the key itself. */
  keys?: ProviderKey[];
  /** Computed by the backend (app/providers/pricing.py): peak or off-peak now, until when, and each model's price now. */
  pricing_now?: PricingNow;
  created_at: string;
};

export type EndpointKind = "chat" | "models" | "balance" | "pricing" | "status" | "docs" | "other";
export type OwnEndpoint = { id?: string; label: string; url: string; method: "GET" | "POST"; kind: EndpointKind; purpose: string; auth: boolean };
export type ProviderEndpoint = OwnEndpoint & {
  id: string;
  source: "known" | "derived" | "yours";
  checkable: boolean;
  last_check: { ok: boolean; status: number | null; ms: number; note: string; at: number } | null;
};
export type KeyBalance = { key_id: string; label: string; ok: boolean; available: boolean | null; balances: { currency: string; total: string; granted?: string; topped_up?: string }[]; note: string };

export type ProviderKey = { id: string; label: string; hint: string; enabled: boolean; resting_until: number | null; resting_why: string | null };

export type ModelPrice = { input: number | null; cached_input: number | null; output: number | null };

export type PricingNow = {
  scheduled: boolean;
  peak: boolean | null;
  /** ISO time of the next switch between peak and off-peak */
  until: string | null;
  /** e.g. "Peak Mon–Fri 01:00–04:00 and 06:00–10:00 UTC. Off-peak at 50% of the peak price." */
  summary: string;
  off_peak_factor?: number;
  /** price: the dollar price changes; quota: the plan's credits are used faster at peak (Z.ai) */
  charges?: "price" | "quota";
  /** Only these models follow the hours (OpenCode Go's DeepSeek models); empty means every model. */
  applies_to?: string[];
  /** Whether the provider's default model follows the hours: the card badge is about that model. */
  default_affected?: boolean;
  models: Record<string, ModelPrice>;
  /** Models priced from the price book, not by the provider: model → where the estimate came from. Shown with "~". */
  estimates?: Record<string, string>;
};

/** What the backend found when it looked up a provider's prices (POST /providers/discover-prices). */
export type PriceDiscovery = {
  found: boolean;
  source: string;
  url: string;
  models: Record<string, ModelPrice>;
  schedule: PriceSchedule | null;
  estimate: boolean;
  tried: { source: string; url: string; ok: boolean; note: string }[];
};

export type PriceSchedule = {
  tz?: string;
  peak: { days: string; from: string; to: string }[];
  off_peak_factor?: number;
  off_peak_dates?: string[];
  models?: string[];
  charges?: "price" | "quota";
};

/** "$0.15 in · $0.60 out" for one model's price per million tokens. */
export function formatPrice(price: ModelPrice | undefined, estimate = false): string {
  if (!price) return "";
  if (estimate) return `~${formatPrice(price)}`;
  const usd = (n: number) => `$${n < 0.1 ? Number(n.toFixed(4)) : Number(n.toFixed(2))}`;
  return [price.input != null && `${usd(price.input)} in`, price.output != null && `${usd(price.output)} out`].filter(Boolean).join(" · ");
}

export type SpeedTier = "fast" | "ok" | "slow" | "down" | "unknown";
export type ProviderSpeed = {
  provider_id: number;
  plan: "paid" | "free";
  tier: SpeedTier;
  ttft_ms: number | null;
  total_ms: number | null;
  tokens_per_s: number | null;
  success_rate: number | null;
  samples: number;
  usable: boolean;
  selectable: boolean;
  last_error: { kind: string; at: string } | null;
  cooldown_until: string | null;
};
export type SpeedData = { mode: "speed" | "order"; order: number[]; providers: ProviderSpeed[] };

export const SPEED_TIER: Record<SpeedTier, { label: string; tone: "success" | "warning" | "danger" | "info" | "neutral" }> = {
  fast: { label: "Fast", tone: "success" },
  ok: { label: "OK", tone: "info" },
  slow: { label: "Slow", tone: "warning" },
  down: { label: "Cooling down", tone: "danger" },
  unknown: { label: "Not measured", tone: "neutral" },
};

export const ERROR_KIND: Record<string, string> = {
  slow: "did not answer in time",
  quota: "out of quota or rate limited",
  auth: "key or sign-in rejected",
  invalid: "rejected the request",
  server: "provider error",
  network: "unreachable",
  other: "failed",
};

export const seconds = (ms: number | null) => (ms == null ? "–" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

export type ProviderTest = { ok: boolean; message: string; ms?: number };

/** What the catalogue knows about one model: how much it can read, and whether (and how) we can control its thinking. */
export type ModelInfo = {
  model: string;
  context_window: number;
  /** Tokens at which older turns are summarised (a share of the window). */
  compact_at: number;
  reasoning: "toggle" | "effort" | null;
  effort_levels: string[];
};

/** Starting points for the add form. Every provider here speaks the OpenAI chat-completions API. */
export type Preset = {
  id: string;
  name: string;
  base_url: string;
  default_model: string;
  needsKey: boolean;
  /** Published prices (USD per 1M tokens), filled in when you pick the preset. With a schedule they are the peak prices. */
  prices?: Record<string, ModelPrice>;
  schedule?: PriceSchedule;
};

export const PRESETS: Preset[] = [
  { id: "opencode-go", name: "OpenCode Go", base_url: "https://opencode.ai/inference/go/openai/v1", default_model: "glm-5.3", needsKey: true },
  { id: "zai", name: "Z.ai GLM", base_url: "https://api.z.ai/api/coding/paas/v4", default_model: "glm-5.3", needsKey: true },
  { id: "openai", name: "OpenAI", base_url: "https://api.openai.com/v1", default_model: "", needsKey: true },
  { id: "anthropic", name: "Anthropic", base_url: "https://api.anthropic.com/v1", default_model: "", needsKey: true },
  { id: "openrouter", name: "OpenRouter", base_url: "https://openrouter.ai/api/v1", default_model: "", needsKey: true },
  { id: "ollama", name: "Ollama (local)", base_url: "http://localhost:11434/v1", default_model: "", needsKey: false },
  { id: "groq", name: "Groq", base_url: "https://api.groq.com/openai/v1", default_model: "llama-3.3-70b-versatile", needsKey: true },
  { id: "cerebras", name: "Cerebras", base_url: "https://api.cerebras.ai/v1", default_model: "gpt-oss-120b", needsKey: true },
  { id: "gemini", name: "Google Gemini", base_url: "https://generativelanguage.googleapis.com/v1beta/openai", default_model: "gemini-3.1-flash-lite", needsKey: true },
  { id: "nvidia-nim", name: "NVIDIA NIM", base_url: "https://integrate.api.nvidia.com/v1", default_model: "nvidia/nemotron-3-ultra-550b-a55b", needsKey: true },
  { id: "mistral", name: "Mistral", base_url: "https://api.mistral.ai/v1", default_model: "devstral-small-latest", needsKey: true },
  { id: "sambanova", name: "SambaNova", base_url: "https://api.sambanova.ai/v1", default_model: "Meta-Llama-3.3-70B-Instruct", needsKey: true },
  { id: "llm7", name: "LLM7.io", base_url: "https://api.llm7.io/v1", default_model: "default", needsKey: true },
  { id: "kilo", name: "Kilo.ai", base_url: "https://api.kilo.ai/api/gateway", default_model: "kilo-auto/free", needsKey: true },
  { id: "huggingface", name: "Hugging Face", base_url: "https://router.huggingface.co/v1", default_model: "Qwen/Qwen3-Coder-480B-A35B-Instruct:fastest", needsKey: true },
  { id: "zenmux", name: "ZenMux", base_url: "https://zenmux.ai/api/v1", default_model: "deepseek/deepseek-v4-flash-free", needsKey: true },
  { id: "tokenrouter", name: "TokenRouter", base_url: "https://api.tokenrouter.com/v1", default_model: "moonshotai/kimi-k3-free", needsKey: true },
  { id: "nararoute", name: "NaraRoute", base_url: "https://router.bynara.id/v1", default_model: "kimi-k3-free", needsKey: true },
  { id: "orcarouter", name: "OrcaRouter", base_url: "https://api.orcarouter.ai/v1", default_model: "deepseek/deepseek-v4-flash-free", needsKey: true },
  { id: "xkiro", name: "xKiro", base_url: "https://api.xkiro.com/v1", default_model: "qwen/qwen3.7-flash:free", needsKey: true },
  { id: "ollama-cloud", name: "Ollama Cloud", base_url: "https://ollama.com/v1", default_model: "glm-5.3", needsKey: true },
  { id: "agnes", name: "Agnes AI", base_url: "https://apihub.agnes-ai.com/v1", default_model: "agnes-2.0-flash", needsKey: true },
  { id: "alibaba-cloud", name: "Alibaba Cloud", base_url: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", default_model: "", needsKey: true },
  { id: "atlascloud", name: "Atlas Cloud", base_url: "https://api.atlascloud.ai/v1", default_model: "deepseek-ai/deepseek-v4-flash", needsKey: true },
  { id: "cheaperinference", name: "Cheaper Inference", base_url: "https://api.cheaperinference.com/v1", default_model: "gpt-5.4-mini", needsKey: true },
  { id: "chutes", name: "Chutes", base_url: "https://llm.chutes.ai/v1", default_model: "Qwen/Qwen3-32B-TEE", needsKey: true },
  { id: "cline-pass", name: "ClinePass", base_url: "https://api.cline.bot/api/v1", default_model: "cline-pass/kimi-k3", needsKey: true },
  { id: "cohere", name: "Cohere", base_url: "https://api.cohere.ai/compatibility/v1", default_model: "command-a-plus-05-2026", needsKey: true },
  { id: "deepinfra", name: "DeepInfra", base_url: "https://api.deepinfra.com/v1/openai", default_model: "deepseek-ai/DeepSeek-V4-Flash", needsKey: true },
  {
    id: "deepseek",
    name: "DeepSeek API",
    base_url: "https://api.deepseek.com",
    default_model: "deepseek-flash",
    needsKey: true,
    // api-docs.deepseek.com/quick_start/pricing (12 Nov 2026); "Find prices" refreshes them from that page.
    prices: { "deepseek-flash": { input: 0.3, cached_input: 0.006, output: 1.2 }, "deepseek-v4-pro": { input: 1.32, cached_input: 0.044, output: 3.96 } },
    schedule: { tz: "UTC", peak: [{ days: "mon-fri", from: "01:00", to: "04:00" }, { days: "mon-fri", from: "06:00", to: "10:00" }], off_peak_factor: 0.5, off_peak_dates: [] },
  },
  { id: "experiential", name: "Experiential Labs", base_url: "https://api.experientiallabs.ai/v1", default_model: "union-alpha", needsKey: true },
  { id: "featherless", name: "Featherless AI", base_url: "https://api.featherless.ai/v1", default_model: "Qwen/Qwen3-32B", needsKey: true },
  { id: "fireworks", name: "Fireworks AI", base_url: "https://api.fireworks.ai/inference/v1", default_model: "accounts/fireworks/models/llama-v3p3-70b-instruct", needsKey: true },
  { id: "kimi", name: "Kimi API", base_url: "https://api.moonshot.ai/v1", default_model: "kimi-k2.5", needsKey: true },
  { id: "kimi-code", name: "Kimi Code", base_url: "https://api.kimi.com/coding/v1", default_model: "k3", needsKey: true },
  { id: "lightning", name: "Lightning AI", base_url: "https://lightning.ai/api/v1", default_model: "lightning-ai/Qwen3.8-27B", needsKey: true },
  { id: "minimax", name: "MiniMax", base_url: "https://api.minimax.io/v1", default_model: "MiniMax-M3", needsKey: true },
  { id: "mistral-codestral", name: "Mistral Codestral", base_url: "https://codestral.mistral.ai/v1", default_model: "codestral-latest", needsKey: true },
  { id: "nebius", name: "Nebius Token Factory", base_url: "https://api.tokenfactory.nebius.com/v1", default_model: "Qwen/Qwen3-30B-A3B", needsKey: true },
  { id: "novita", name: "Novita AI", base_url: "https://api.novita.ai/openai/v1", default_model: "deepseek/deepseek-v4-flash-0731", needsKey: true },
  { id: "opper", name: "Opper", base_url: "https://api.opper.ai/v3/compat", default_model: "claude-sonnet-4-6", needsKey: true },
  { id: "poolside", name: "Poolside AI", base_url: "https://inference.poolside.ai/v1", default_model: "poolside/laguna-s-2.1", needsKey: true },
  { id: "qwencloud-coding", name: "QwenCloud Coding Plan", base_url: "https://coding-intl.dashscope.aliyuncs.com/v1", default_model: "qwen3.7-plus", needsKey: true },
  { id: "qwencloud", name: "QwenCloud Token Plan", base_url: "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1", default_model: "qwen3.7-plus", needsKey: true },
  { id: "scaleway", name: "Scaleway", base_url: "https://api.scaleway.ai/v1", default_model: "deepseek/deepseek-v4-flash", needsKey: true },
  { id: "siliconflow", name: "SiliconFlow", base_url: "https://api.siliconflow.com/v1", default_model: "Qwen/Qwen3-32B", needsKey: true },
  { id: "together", name: "Together AI", base_url: "https://api.together.ai/v1", default_model: "zai-org/GLM-5.2", needsKey: true },
  { id: "vercel", name: "Vercel AI Gateway", base_url: "https://ai-gateway.vercel.sh/v1", default_model: "openai/gpt-5.5", needsKey: true },
  { id: "wandb", name: "W&B Inference", base_url: "https://api.inference.wandb.ai/v1", default_model: "openai/gpt-oss-20b", needsKey: true },
  { id: "wafer", name: "Wafer", base_url: "https://pass.wafer.ai/v1", default_model: "DeepSeek-V4-Pro", needsKey: true },
  { id: "xai", name: "xAI (Grok)", base_url: "https://api.x.ai/v1", default_model: "grok-4.5", needsKey: true },
  { id: "zai-api", name: "Z.ai API (pay as you go)", base_url: "https://api.z.ai/api/paas/v4", default_model: "glm-4.7-flash", needsKey: true },
  { id: "custom", name: "Other", base_url: "", default_model: "", needsKey: true },
];

export const usesLogin = (baseUrl: string) => baseUrl.includes("opencode.ai");

export const hostOf = (url: string) => {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
};

/** Which brand logo (public/logos/<name>.svg) goes with an address. Anything unknown gets the generic mark. */
const LOGOS: [match: string, logo: string][] = [
  ["opencode.ai", "opencode"],
  ["z.ai", "zai"],
  ["openai.com", "openai"],
  ["anthropic.com", "anthropic"],
  ["claude.ai", "claude"],
  ["openrouter.ai", "openrouter"],
  ["deepseek.com", "deepseek"],
  ["10.251.0.11", "claude"],  // the relay to the PC's local Opus-5.5 (docs/48)
  ["11434", "ollama"],
  ["ollama.com", "ollama"],
];

export function logoFor(baseUrl: string): string | null {
  const url = baseUrl.toLowerCase();
  return LOGOS.find(([match]) => url.includes(match))?.[1] ?? null;
}
