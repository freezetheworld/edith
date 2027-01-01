// Choosing a slash command from the composer. Pure functions, so ranking and grouping can be tested without a browser.

import type { SlashCommand } from "./agent";

/** The order the menu shows: what you do most often, first. Unknown groups go last, alphabetically by name. */
export const COMMAND_GROUPS = ["Chat", "Plan & goals", "Memory", "Learning", "Packs", "Agent", "Help"];

const groupRank = (group?: string) => {
  const index = COMMAND_GROUPS.indexOf(group ?? "Chat");
  return index < 0 ? COMMAND_GROUPS.length : index;
};

/** Rank a command for a query: exact name or alias, then prefix, then substring, then description. */
function score(command: SlashCommand, query: string): number {
  if (!query) return 0;
  const names = [command.name, ...(command.aliases ?? [])].map((name) => name.toLowerCase());
  if (names.includes(query)) return 0;
  if (names.some((name) => name.startsWith(query))) return 1;
  if (names.some((name) => name.includes(query))) return 2;
  if (command.usage.toLowerCase().includes(query) || command.description.toLowerCase().includes(query)) return 3;
  return Number.POSITIVE_INFINITY;
}

/** Commands matching what was typed after "/", best match first, in menu group order. */
export function filterCommands(commands: readonly SlashCommand[], query: string): SlashCommand[] {
  const needle = query.trim().toLowerCase().replace(/^\//, "");
  return commands
    .map((command) => ({ command, rank: score(command, needle) }))
    .filter((row) => Number.isFinite(row.rank))
    .sort(
      (a, b) =>
        a.rank - b.rank ||
        groupRank(a.command.group) - groupRank(b.command.group) ||
        a.command.name.localeCompare(b.command.name),
    )
    .map((row) => row.command);
}

/** The command a typed name refers to, including aliases. */
export function findCommand(commands: readonly SlashCommand[], name: string | undefined): SlashCommand | undefined {
  if (!name) return undefined;
  return commands.find((command) => command.name === name || command.aliases?.includes(name));
}
