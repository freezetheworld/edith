import { ActivityIcon, BotIcon, BrainIcon, FolderOpenIcon, GlobeIcon, InfoIcon, KeyRoundIcon, LayersIcon, LightbulbIcon, PuzzleIcon, ServerIcon, SettingsIcon, SproutIcon, SparklesIcon, VaultIcon } from "lucide-react";
import type { ComponentType } from "react";
import { ClaudeMark } from "@/components/icons/claude-mark";

/** A lucide icon, or a mask mark such as ClaudeMark. Both take a size and an optional stroke width. */
export type NavItem = { href: string; label: string; icon: ComponentType<{ className?: string; strokeWidth?: number }>; keywords?: string; description?: string };


// The menu shows these and one Settings entry. Ctrl K and the breadcrumb use them too. Add a page here and it appears in all of them.
export const NAV: NavItem[] = [
  { href: "/agent", label: "Agent", icon: BotIcon, keywords: "chat browser linkedin jobs", description: "Chat, browse and run goals" },
  { href: "/claude", label: "Claude", icon: ClaudeMark, keywords: "claude anthropic lead orchestrate missions agents crew spawn worktree", description: "Claude leads, EDITH's agents build" },
  { href: "/activity", label: "Activity", icon: ActivityIcon, keywords: "activity journal history undo memories skills packs lessons grown by herself autonomous", description: "What EDITH did by herself, with undo" },
  { href: "/vault", label: "Vault", icon: VaultIcon, keywords: "vault notes files playbooks skills lessons learned missions charter markdown history", description: "Notes, playbooks and lessons, with history" },
];

// These live only under Settings (and Ctrl K): the menu does not list them.
export const SETTINGS_NAV: NavItem[] = [
  { href: "/settings/about", label: "About this agent", icon: InfoIcon, keywords: "setup start lineage backup owner family succession", description: "Checklist, lineage, backup" },
  { href: "/settings/ai-providers", label: "AI providers", icon: SparklesIcon, keywords: "models keys api openai glm anthropic", description: "Models and API keys" },
  { href: "/settings/claude-accounts", label: "Claude accounts", icon: KeyRoundIcon, keywords: "claude code login account subscription anthropic limit switch failover", description: "Logins Claude Code runs on" },
  { href: "/settings/devices", label: "Devices", icon: ServerIcon, keywords: "ssh adb android phone server vm raspberry keys remote machines", description: "SSH hosts and Android devices" },
  { href: "/settings/plugins", label: "Plugins", icon: PuzzleIcon, keywords: "capabilities packs tools skills mcp plugins kernel unload switch", description: "See and switch what EDITH is made of" },
  { href: "/settings/browser", label: "Agent browser", icon: GlobeIcon, keywords: "tabs docker chromium container start stop idle", description: "Its container, tabs and when it closes" },
  { href: "/settings/workspace", label: "Agent workspace", icon: FolderOpenIcon, keywords: "code root folder desktop home workspace project files paths", description: "Where EDITH reads and writes code" },
  { href: "/settings/modes", label: "Modes & skills", icon: LayersIcon, keywords: "modes coding research edith skills packs playbooks thinking autonomy instructions", description: "Each mode, and the skills it can use" },
  { href: "/settings/memory", label: "Memory & charter", icon: BrainIcon, keywords: "remember charter facts people", description: "What it knows and who it serves" },
  { href: "/selfedit", label: "Self-edit", icon: SproutIcon, keywords: "self edit proposals own code approve grown growth drafts packs", description: "Changes EDITH proposed to herself, and pack drafts" },
  { href: "/settings/learning", label: "Learning", icon: LightbulbIcon, keywords: "lessons incidents corrections trial retired reviewer learn", description: "What it has learned and what is still on trial" },
];

export const SETTINGS: NavItem = { href: "/settings", label: "Settings", icon: SettingsIcon, description: "AI providers, plugins, devices, memory and more" };

export const isCurrent = (pathname: string, href: string) => (href === "/" ? pathname === "/" : pathname.startsWith(href));

/** Breadcrumb trail for a path, e.g. /settings/ai-providers → Settings, AI providers. */
export function crumbs(pathname: string): string[] {
  const settings = SETTINGS_NAV.find((item) => pathname.startsWith(item.href));
  if (settings) return [SETTINGS.label, settings.label];
  if (pathname.startsWith(SETTINGS.href)) return [SETTINGS.label];
  const page = NAV.find((item) => isCurrent(pathname, item.href));
  return [page?.label ?? "Sanctuary"];
}

/** The agent page listens for these in the address hash, so any screen can link into a chat. */
export const NEW_CHAT_HREF = "/agent#new";
export const chatHref = (id: number) => `/agent#chat-${id}`;
