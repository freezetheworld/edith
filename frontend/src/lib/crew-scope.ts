import type { AgentMessage, CrewMember, Source, WebActivity } from "@/lib/agent";
import { collectSources } from "@/lib/sources";

/** One of the agents whose work the Tools and Sources panels can show: the chat itself, or a crew member it started. */
export type Member = { key: string; chat: number; name: string; emoji: string; dot: string; ring: string; running: boolean; main?: boolean };

// A colour per agent, stable for the life of the chat: dots, rings and filters all use it so you can follow one agent by colour.
const COLOURS = [
  { dot: "bg-sky-400", ring: "ring-sky-400" },
  { dot: "bg-amber-400", ring: "ring-amber-400" },
  { dot: "bg-emerald-400", ring: "ring-emerald-400" },
  { dot: "bg-fuchsia-400", ring: "ring-fuchsia-400" },
  { dot: "bg-rose-400", ring: "ring-rose-400" },
  { dot: "bg-cyan-400", ring: "ring-cyan-400" },
  { dot: "bg-lime-400", ring: "ring-lime-400" },
  { dot: "bg-orange-400", ring: "ring-orange-400" },
];

export function membersOf(chat: number, running: boolean, crew: CrewMember[]): Member[] {
  const main: Member = { key: "main", chat, name: "Main", emoji: "✦", dot: "bg-foreground/60", ring: "ring-foreground/40", running, main: true };
  return [main, ...crew.map((m, i) => ({ key: `c${m.id}`, chat: m.id, name: m.agent.charAt(0).toUpperCase() + m.agent.slice(1), emoji: m.emoji, ...COLOURS[i % COLOURS.length]!, running: m.status === "running" }))];
}

export type SourceGroup = { member: Member; sources: Source[]; live?: WebActivity };

/** Each member's own sources (every chat numbers its own, so [2] means different pages in different chats). */
export function groupSources(members: Member[], messagesOf: (id: number) => AgentMessage[] | undefined, webOf: (id: number) => WebActivity | undefined): SourceGroup[] {
  return members.map((member) => ({ member, sources: collectSources(messagesOf(member.chat), webOf(member.chat)), live: webOf(member.chat) }));
}

const norm = (url: string) => url.replace(/#.*$/, "").replace(/\/$/, "").toLowerCase();

export type SourceEntry = { source: Source; members: Member[] };

/** The same page found by several agents becomes one entry that remembers who used it. */
export function dedupe(groups: SourceGroup[]): SourceEntry[] {
  const seen = new Map<string, SourceEntry>();
  for (const g of groups)
    for (const source of g.sources) {
      const key = norm(source.url);
      const have = seen.get(key);
      if (!have) seen.set(key, { source, members: [g.member] });
      else {
        if (!have.members.includes(g.member)) have.members.push(g.member); // one agent can find the same page twice
        if (source.status === "read" && have.source.status !== "read") have.source = source;
      }
    }
  return [...seen.values()];
}
