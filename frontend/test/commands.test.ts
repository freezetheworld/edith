import assert from "node:assert/strict";
import { test } from "node:test";
import type { SlashCommand } from "../src/lib/agent.ts";
import { filterCommands, findCommand } from "../src/lib/commands.ts";

const command = (name: string, group: string, extra: Partial<SlashCommand> = {}): SlashCommand => ({
  name,
  usage: `/${name}`,
  description: `${name} command`,
  group,
  ...extra,
});

const commands: SlashCommand[] = [
  command("status", "Chat"),
  command("compact", "Chat"),
  command("btw", "Chat", { aliases: ["steer"], running: true }),
  command("remember", "Memory"),
  command("learn", "Learning"),
  command("help", "Help"),
];

test("exact names, aliases, prefixes and descriptions all match, best first", () => {
  assert.deepEqual(filterCommands(commands, "status").map((c) => c.name), ["status"]);
  assert.deepEqual(filterCommands(commands, "steer").map((c) => c.name), ["btw"]); // alias
  assert.deepEqual(filterCommands(commands, "compa").map((c) => c.name), ["compact"]);
  assert.deepEqual(filterCommands(commands, "command").map((c) => c.name).sort(), ["btw", "compact", "help", "learn", "remember", "status"]);
});

test("an empty query lists every command in menu group order", () => {
  assert.deepEqual(filterCommands(commands, "").map((c) => c.name), ["btw", "compact", "status", "remember", "learn", "help"]);
});

test("nothing matches a name that is not there", () => {
  assert.deepEqual(filterCommands(commands, "zzz"), []);
});

test("findCommand resolves aliases and unknown names", () => {
  assert.equal(findCommand(commands, "steer")?.name, "btw");
  assert.equal(findCommand(commands, "help")?.name, "help");
  assert.equal(findCommand(commands, "nope"), undefined);
  assert.equal(findCommand(commands, undefined), undefined);
});

test("a client action survives filtering, so the composer can open the picker", () => {
  const picker = command("provider", "Agent", { action: "model_picker" });
  assert.equal(filterCommands([...commands, picker], "provider")[0]?.action, "model_picker");
});
