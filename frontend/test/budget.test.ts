import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentCall, AgentMessage } from "../src/lib/agent.ts";
import { endedOnBudget, formatUsd, priceCalls, stepMeter, turnSteps } from "../src/lib/budget.ts";
import type { Provider } from "../src/lib/providers.ts";

let id = 0;
const msg = (kind: AgentMessage["kind"], data: Partial<AgentMessage["data"]> = {}, content = "x"): AgentMessage => ({ id: ++id, kind, content, data: data as AgentMessage["data"], created_at: "" });
const call = (provider: string, p: number, c: number, cached = 0): AgentCall => ({ id: ++id, at: "", provider, model: "m", prompt_tokens: p, cached_prompt_tokens: cached, completion_tokens: c, latency_ms: 1, estimated: false });
const prov = (name: string, i: number | null, o: number | null, cached: number | null = null) => ({ name, input_per_mtok: i, cached_input_per_mtok: cached, output_per_mtok: o, model_prices: {} }) as Provider;

test("steps count the model's tool-calling replies in the current turn only", () => {
  const turn = [msg("user"), msg("assistant", { tool_calls: [{}] }, ""), msg("tool"), msg("assistant", { tool_calls: [{}, {}] }, ""), msg("tool"), msg("assistant")];
  assert.equal(turnSteps(turn), 2); // the final answer has no tool calls
  assert.equal(turnSteps([...turn, msg("user"), msg("assistant", { tool_calls: [{}] }, "")]), 1); // your next message starts a fresh turn
  assert.equal(turnSteps(undefined), 0);
});

test("bookkeeping rounds cost no step, as in the backend (their names come in the session payload)", () => {
  const turn = [
    msg("user"),
    msg("assistant", { tool_calls: [{ name: "use" }, { name: "plan_set" }] }, ""),
    msg("tool"),
    msg("assistant", { tool_calls: [{ name: "code_read" }] }, ""),
    msg("tool"),
  ];
  assert.equal(turnSteps(turn, ["plan_set", "use"]), 1);
  assert.equal(turnSteps(turn), 2); // without the payload list everything counts, as before
});

test("the meter warns at the same point the backend warns the model, and can pass its limit when extended", () => {
  assert.equal(stepMeter(29, 40)?.tone, "ok");
  assert.equal(stepMeter(30, 40)?.tone, "warn");
  assert.equal(stepMeter(40, 40)?.tone, "full");
  const extended = stepMeter(50, 40);
  assert.equal(extended?.extended, true);
  assert.equal(extended?.pct, 100);
  assert.equal(stepMeter(3, 0), null);
});

test("a chat that ended on its budget is recognised until you reply", () => {
  const stopped = [msg("user"), msg("assistant", { tool_calls: [{}] }, ""), msg("tool"), msg("assistant", { handoff: true }, "Done so far: ...")];
  assert.equal(endedOnBudget(stopped), true);
  assert.equal(endedOnBudget([...stopped, msg("user")]), false);
  assert.equal(endedOnBudget([msg("user"), msg("assistant", {}, "A normal answer")]), false);
  assert.equal(endedOnBudget([msg("user"), msg("assistant", { handoff: true, streaming: true }, "partial")]), false); // still streaming: fall through to nothing
  assert.equal(endedOnBudget([]), false);
});

test("cost uses each provider's price per million tokens and never counts unpriced tokens as free", () => {
  const providers = [prov("Paid", 3, 15), prov("FreeTier", null, null), prov("OutputOnly", null, 2)];
  const s = priceCalls([call("Paid", 1_000_000, 100_000), call("FreeTier", 500, 500), call("OutputOnly", 10, 1_000_000), call("Removed", 7, 3)], providers);
  assert.ok(Math.abs(s.usd - (3 + 1.5 + 2)) < 1e-9);
  assert.equal(s.pricedTokens, 1_100_000 + 1_000_010);
  assert.equal(s.unpricedTokens, 1000 + 10); // the free provider and the removed one
});

test("cached prompt tokens use the provider's cached price, not the full input price", () => {
  const s = priceCalls([call("Paid", 1_000_000, 500_000, 400_000)], [prov("Paid", 2, 10, 0.5)]);
  assert.ok(Math.abs(s.usd - (600_000 * 2 + 400_000 * 0.5 + 500_000 * 10) / 1e6) < 1e-9);
});

test("money is shown with enough digits to see small spends", () => {
  assert.equal(formatUsd(0), "$0.00");
  assert.equal(formatUsd(0.00432), "$0.0043");
  assert.equal(formatUsd(1.2345), "$1.23");
});
