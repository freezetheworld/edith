"use client";

// Which component draws each panel. The server's panel list (FEATURE.toml manifests plus the panels the agent published)
// decides which panels exist, their order, icon and kind; this file only maps a kind to a renderer.
//   react:<key>  a body below, keyed by PANEL_COMPONENTS[key] (add a line here when a feature brings its own panel)
//   markdown | table | iframe | artifact  GenericPanel, with no frontend code at all

import type { ComponentType, ReactNode } from "react";
import { BookOpenTextIcon, FileDiffIcon, GlobeIcon, PanelRightIcon, PlayIcon, SquareTerminalIcon, UsersIcon, WrenchIcon } from "lucide-react";
import { BrowserStage } from "@/components/browser-stage";
import { ClaudeSpark } from "@/components/icons/claude";
import { SourcesBody } from "@/components/sources-panel";
import type { AgentActivity, AgentMessage, CrewMember, RosterAgent, TerminalRun } from "@/lib/agent";
import type { CodeChange } from "@/lib/code-changes";
import type { Member, SourceGroup } from "@/lib/crew-scope";
import type { PanelView } from "@/lib/panels";
import type { Provider } from "@/lib/providers";
import { AgentsBody } from "../crew/agents-panel";
import { ActivityBody } from "./activity-panel";
import { ClaudeBody } from "./claude-panel";
import { CodeChangesBody } from "./code-changes-panel";
import { GenericPanel } from "./generic-panel";
import { TerminalBody } from "./terminal-panel";
import { YoutubeBody } from "./youtube-panel";

/** Everything the agent view knows about the open chat that a panel body or its header button may show. */
export type PanelData = {
  messages: AgentMessage[] | undefined;
  groups: SourceGroup[];
  sourceTotal: number;
  searching: boolean;
  activity: AgentActivity | null;
  members: Member[];
  messagesOf: (id: number) => AgentMessage[] | undefined;
  providers: Provider[] | null;
  running: boolean;
  stepCount: number;
  usedTools: boolean;
  changes: CodeChange[];
  turnStartId: number;
  currentCount: number;
  crew: CrewMember[];
  roster: RosterAgent[];
  terminalRuns: TerminalRun[];
  /** The open chat, and whether any agent is running (the browser panel's live view shows who is driving). */
  sessionId: number | null;
  agentBusy: boolean;
};

export type PanelBodyProps = { view: PanelView; data: PanelData };

export const GENERIC_KINDS = ["markdown", "table", "iframe", "artifact"] as const;

/** react:<key> → its body. */
export const PANEL_COMPONENTS: Record<string, ComponentType<PanelBodyProps>> = {
  sources: ({ data }) => <SourcesBody groups={data.groups} />,
  tools: ({ data }) => <ActivityBody activity={data.activity} members={data.members} messagesOf={data.messagesOf} providers={data.providers} running={data.running} />,
  changes: ({ data }) => <CodeChangesBody changes={data.changes} turnStartId={data.turnStartId} />,
  agents: ({ data }) => <AgentsBody crew={data.crew} roster={data.roster} />,
  terminals: ({ data }) => <TerminalBody members={data.members} runs={data.terminalRuns} />,
  claude: () => <ClaudeBody />,
  youtube: () => <YoutubeBody />,
  browser: ({ data }) => <BrowserStage agentBusy={data.agentBusy} bare className="min-h-0 flex-1" sessionId={data.sessionId} />,
};

/** The icon names a manifest may give (FEATURE.toml `icon`). Unknown names get a plain panel icon. */
const ICONS: Record<string, ComponentType<{ className?: string }>> = {
  book: BookOpenTextIcon,
  wrench: WrenchIcon,
  diff: FileDiffIcon,
  users: UsersIcon,
  terminal: SquareTerminalIcon,
  play: PlayIcon,
  sparkles: ClaudeSpark,
  browser: GlobeIcon,
  panel: PanelRightIcon,
};

export function panelIcon(name: string, className = "size-4"): ReactNode {
  const Icon = ICONS[name] ?? PanelRightIcon;
  return <Icon className={className} />;
}

export type Badge = { n: number; tone: "brand" | "muted" | "faded"; title?: string };

/** What a react panel adds beyond the generic rules: when it opens by itself, its width, its header badge and ping. */
type Extra = { auto?: (d: PanelData) => boolean; rem?: number; count?: false; badge?: (d: PanelData) => Badge | null; ping?: (d: PanelData) => string | null };

const count = (n: number, tone: Badge["tone"] = "muted"): Badge | null => (n > 0 ? { n, tone } : null);

const EXTRA: Record<string, Extra> = {
  // Sources opens the moment the agent starts searching; Tools the moment a tool runs; Changes when this turn changed a file.
  sources: { rem: 22, auto: (d) => d.sourceTotal > 0 || d.searching, badge: (d) => count(d.sourceTotal, "brand"), ping: (d) => (d.searching ? "bg-info" : null) },
  tools: { rem: 24, auto: (d) => d.usedTools, badge: (d) => count(d.stepCount), ping: (d) => (d.running ? "bg-info" : null) },
  changes: {
    rem: 24,
    count: false, // the header badge says it; the panel itself splits this turn from earlier ones
    auto: (d) => d.currentCount > 0,
    badge: (d) => {
      if (d.currentCount > 0) return { n: d.currentCount, tone: "muted", title: `${d.currentCount} files changed this turn` };
      const earlier = Math.max(0, d.changes.length - d.currentCount);
      return earlier > 0 ? { n: earlier, tone: "faded", title: `${earlier} earlier changes` } : null;
    },
  },
  agents: { rem: 22, auto: () => false, badge: (d) => count(d.crew.length), ping: (d) => (d.crew.some((m) => m.status === "running") ? "bg-info" : null) },
  terminals: { rem: 26, auto: (d) => d.terminalRuns.length > 0, badge: (d) => count(d.terminalRuns.length), ping: (d) => (d.terminalRuns.some((r) => r.running) ? "bg-emerald-400" : null) },
  claude: { rem: 26 },
  youtube: { rem: 22 },
  browser: { rem: 40 }, // the live page needs room; drag its edge like any other panel
};

const slug = (raw: unknown) => {
  const s = String(raw ?? "").trim().toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32);
  return s.startsWith("p-") ? s : `p-${s}`;
};

/** How many times the agent published this panel in the chat: a new publish re-reads its content. */
export function publishCount(view: PanelView, messages: AgentMessage[] | undefined): number {
  return (messages ?? []).filter((m) => m.kind === "tool" && m.data.name === "panel_publish" && slug(m.data.args?.id) === view.id).length;
}

/** The generic rule: a tool in the panel's auto_open_on ran in this chat (a published panel: its own publish). */
function ranOpener(view: PanelView, messages: AgentMessage[] | undefined): boolean {
  const openers = view.auto_open_on ?? [];
  if (openers.length === 0) return false;
  return (messages ?? []).some(
    (m) => m.kind === "tool" && !!m.data.name && openers.includes(m.data.name) && (m.data.name !== "panel_publish" || slug(m.data.args?.id) === view.id),
  );
}

const reactKey = (view: PanelView) => (view.kind?.startsWith("react:") ? view.kind.slice(6) : "");

export function panelAuto(view: PanelView, data: PanelData): boolean {
  const extra = EXTRA[reactKey(view)];
  return extra?.auto ? extra.auto(data) : ranOpener(view, data.messages);
}

export function panelRem(view: PanelView): number {
  return EXTRA[reactKey(view)]?.rem ?? (view.wide ? 26 : 22);
}

export function panelBadge(view: PanelView, data: PanelData): Badge | null {
  return EXTRA[reactKey(view)]?.badge?.(data) ?? null;
}

/** The number in the panel's own header (the same as its button's badge, except where the panel says it itself). */
export function panelCount(view: PanelView, data: PanelData): number | undefined {
  const extra = EXTRA[reactKey(view)];
  return extra?.count === false ? undefined : panelBadge(view, data)?.n;
}

export function panelPing(view: PanelView, data: PanelData): string | null {
  return EXTRA[reactKey(view)]?.ping?.(data) ?? null;
}

/** The panel's body: its react component, or the generic renderer for a published kind. */
export function PanelBody({ view, data }: PanelBodyProps) {
  const key = reactKey(view);
  if (key) {
    const Body = PANEL_COMPONENTS[key];
    return Body ? <Body data={data} view={view} /> : <div className="p-6 text-center text-muted-foreground text-sm">This dashboard has no renderer for {view.kind}.</div>;
  }
  return <GenericPanel id={view.id} version={publishCount(view, data.messages)} />;
}
