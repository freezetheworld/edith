// What a chat has spent: steps against its limit, whether it stopped because it ran out, and what the tokens cost.
// Pure functions over data the app already has, so they can be tested without a browser.

import type { AgentCall, AgentMessage } from "./agent";
import type { Provider } from "./providers";

/** The backend warns the model at this share of the steps (ext/budget.py SOFT_STEPS); the meter turns amber at the same point. */
export const SOFT_STEPS = 0.75;

export type StepMeter = { used: number; max: number; pct: number; tone: "ok" | "warn" | "full"; extended: boolean };

/** Steps taken in the current turn: the model's tool-calling replies since your last message, minus bookkeeping
 * rounds (free in the backend too; their names come in the session payload). This is what the limit counts. */
export function turnSteps(messages: readonly AgentMessage[] | undefined, bookkeeping: readonly string[] = []): number {
  let steps = 0;
  for (const m of messages ?? []) {
    if (m.kind === "user") steps = 0;
    else if (m.kind === "assistant") {
      const calls = (m.data.tool_calls ?? []) as { name?: string }[];
      if (calls.some((c) => !bookkeeping.includes(c.name ?? ""))) steps += 1;
    }
  }
  return steps;
}

/** `used` of `max`. The backend can extend the limit while real progress is being made, so used can pass max. */
export function stepMeter(used: number, max: number): StepMeter | null {
  if (max <= 0) return null;
  const share = used / max;
  return { used, max, pct: Math.min(share, 1) * 100, tone: share >= 1 ? "full" : share >= SOFT_STEPS ? "warn" : "ok", extended: used > max };
}

/** True when the chat's latest answer is a handoff written because the step or time budget ran out, and you have not replied since. */
export function endedOnBudget(messages: readonly AgentMessage[] | undefined): boolean {
  for (const m of [...(messages ?? [])].reverse()) {
    if (m.kind === "user") return false;
    if (m.kind === "assistant" && !m.data.streaming && m.content) return m.data.handoff === true;
  }
  return false;
}

export type Spend = { usd: number; pricedTokens: number; unpricedTokens: number };

/** Dollars for these calls from the prices set on each provider (per million tokens). Calls to a provider with no price are counted as unpriced, never as free. */
export function priceCalls(calls: readonly AgentCall[], providers: readonly Provider[]): Spend {
  const byName = new Map(providers.map((p) => [p.name, p]));
  const spend: Spend = { usd: 0, pricedTokens: 0, unpricedTokens: 0 };
  for (const c of calls) {
    const tokens = c.prompt_tokens + c.completion_tokens;
    if (c.cost_usd !== undefined) {
      // The backend priced it at the time it was made, so peak and off-peak hours are already right.
      if (c.cost_usd === null) spend.unpricedTokens += tokens;
      else {
        spend.usd += c.cost_usd;
        spend.pricedTokens += tokens;
      }
      continue;
    }
    const p = byName.get(c.provider);
    const override = p?.model_prices?.[c.model] ?? {};
    const input = override.input ?? p?.input_per_mtok ?? null;
    const cachedInput = override.cached_input ?? p?.cached_input_per_mtok ?? null;
    const output = override.output ?? p?.output_per_mtok ?? null;
    const cached = Math.min(c.cached_prompt_tokens ?? 0, c.prompt_tokens);
    if (p && (input !== null || cachedInput !== null || output !== null)) {
      spend.usd += ((c.prompt_tokens - cached) * (input ?? 0) + cached * (cachedInput ?? input ?? 0) + c.completion_tokens * (output ?? 0)) / 1e6;
      spend.pricedTokens += tokens;
    } else spend.unpricedTokens += tokens;
  }
  return spend;
}

export function formatUsd(usd: number): string {
  if (usd === 0) return "$0.00";
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;
}
