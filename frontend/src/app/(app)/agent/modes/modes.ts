// Agent modes: the editable shape used by the modal, and the mapping to/from the modes API.

import type { AgentMode, Autonomy, CrewSize, Reasoning } from "@/lib/agent";

export type ModePackState = "off" | "demand" | "start";
export type ModeTier = "paid" | "free" | "any";
export type ModeTab = "details" | "prompt" | "tools" | "limits" | "history";

export type AgentModeDraft = {
  id: number; // 0 = not saved yet
  slug: string;
  name: string;
  emoji: string;
  description: string;
  instructions: string;
  packsStart: string[];
  packsAllowed: string[];
  disabledTools: string[];
  coreTools: string[];
  tier: ModeTier;
  autonomyDefault: Autonomy;
  autonomyCeiling: Autonomy;
  reasoningDefault: Reasoning;
  providerId: number | null;
  crewDefault: CrewSize;
  crewMax: CrewSize;
  maxSteps: number;
  model: string;
  temperature: string;
  isBuiltin: boolean;
  isDefault: boolean;
  version: number;
  profileId: string;
  toolsCount: number;
  updatedAt: string;
};

export const CORE_SAFE = ["ask_user", "panel", "plan_set", "goal_complete", "goal_blocked", "remember", "forget", "vault_list", "vault_read", "vault_write"];

export function fromApi(m: AgentMode): AgentModeDraft {
  return {
    id: m.id,
    slug: m.slug,
    name: m.name,
    emoji: m.emoji,
    description: m.description,
    instructions: m.instructions,
    packsStart: m.packs_start,
    packsAllowed: m.packs_allowed,
    disabledTools: m.disabled_tools,
    coreTools: m.core_tools,
    tier: m.tier,
    autonomyDefault: m.autonomy_default,
    autonomyCeiling: m.autonomy_ceiling,
    reasoningDefault: m.reasoning_default,
    providerId: m.provider_id,
    crewDefault: m.crew_default,
    crewMax: m.crew_max,
    maxSteps: m.max_steps,
    model: m.model,
    temperature: m.temperature == null ? "" : String(m.temperature),
    isBuiltin: m.is_builtin,
    isDefault: m.is_default,
    version: m.version,
    profileId: m.profile_id,
    toolsCount: m.tools_count,
    updatedAt: m.updated_at,
  };
}

export function toPayload(m: AgentModeDraft) {
  return {
    slug: m.slug.trim().toLowerCase(),
    name: m.name.trim(),
    emoji: m.emoji,
    description: m.description,
    instructions: m.instructions,
    packs_start: m.packsStart,
    packs_allowed: m.packsAllowed,
    core_tools: m.coreTools,
    disabled_tools: m.disabledTools,
    tier: m.tier,
    autonomy_default: m.autonomyDefault,
    autonomy_ceiling: m.autonomyCeiling,
    reasoning_default: m.reasoningDefault,
    provider_id: m.providerId,
    model: m.model,
    crew_default: m.crewDefault,
    crew_max: m.crewMax,
    max_steps: m.maxSteps,
    temperature: m.temperature.trim() === "" ? null : Number(m.temperature),
  };
}

export function blankMode(): AgentModeDraft {
  return {
    id: 0,
    slug: "",
    name: "New mode",
    emoji: "✨",
    description: "",
    instructions: "",
    packsStart: [],
    packsAllowed: [],
    disabledTools: [],
    coreTools: ["ask_user"],
    tier: "paid",
    autonomyDefault: "ask",
    autonomyCeiling: "ask",
    reasoningDefault: "",
    providerId: null,
    crewDefault: 4,
    crewMax: 4,
    maxSteps: 40,
    model: "",
    temperature: "",
    isBuiltin: false,
    isDefault: false,
    version: 0,
    profileId: "",
    toolsCount: 0,
    updatedAt: "",
  };
}

export const STATE_LABEL: Record<ModePackState, string> = { off: "Off", demand: "On demand", start: "From start" };

export type Risk = "read" | "act" | "danger";
export const RISK_META: Record<Risk, { label: string; dot: string; text: string }> = {
  read: { label: "Read", dot: "bg-muted-foreground/50", text: "text-muted-foreground" },
  act: { label: "Act", dot: "bg-warning", text: "text-warning-foreground" },
  danger: { label: "Danger", dot: "bg-destructive", text: "text-destructive-foreground" },
};

export function packState(mode: AgentModeDraft, pack: string): ModePackState {
  if (mode.packsStart.includes(pack)) return "start";
  if (mode.packsAllowed.includes(pack)) return "demand";
  return "off";
}

/** Every tool this mode can use, given the pack inventory. On-demand packs count; the pack hides them until use(pack). */
export function modeTools(mode: AgentModeDraft, packTools: Record<string, string[]>): string[] {
  const tools = new Set(mode.coreTools);
  for (const pack of [...mode.packsStart, ...mode.packsAllowed]) for (const tool of packTools[pack] ?? []) tools.add(tool);
  for (const tool of mode.disabledTools) tools.delete(tool);
  return [...tools].sort();
}

export function enabledPackCount(mode: AgentModeDraft) {
  return { start: mode.packsStart.length, demand: mode.packsAllowed.length };
}

export function slugify(value: string): string {
  return value
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 32);
}

export function composePrompt(mode: AgentModeDraft): string {
  return [
    "You are EDITH, the owner's personal agent. [The full base persona and the untrusted-content rules are always included here and cannot be removed by a mode.]",
    "",
    `## Agent mode: ${mode.name}`,
    mode.description.trim(),
    mode.instructions.trim() || "(no instructions yet)",
    "",
    "## How to answer",
    "Markdown, tables for several items, fenced code, no filler, answer first.",
    "",
    "## Permissions",
    `This mode allows at most: ${mode.autonomyCeiling.replace("_", " ")}. The chat's own choice is clamped to that.`,
    "",
    "## Capabilities",
    `From the start: ${mode.packsStart.join(", ") || "none"}. On demand: ${mode.packsAllowed.join(", ") || "none"}.`,
  ].join("\n");
}
