"use client";

// The chat's header: title (click to rename), project and parent chat, the agent-mode switcher in the middle, and the
// buttons that open the panels beside the chat.

import { ArrowUpIcon, ChevronLeftIcon, ChevronRightIcon, FolderIcon, GripVerticalIcon, PanelLeftCloseIcon, PanelLeftOpenIcon, Trash2Icon } from "lucide-react";
import { useState } from "react";
import { StatusBadge } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { type AgentSession, type CrewMember, type Project, SESSION_STATUS } from "@/lib/agent";
import { cn } from "@/lib/utils";


/** One button per side panel, built from the server's panel list by the agent view (panels/registry.tsx). */
export type PanelButton = {
  id: string;
  title: string;
  icon: React.ReactNode;
  open: boolean;
  onToggle: () => void;
  badge: { n: number; tone: "brand" | "muted" | "faded"; title?: string } | null;
  ping: string | null; // the tone of the live dot, or null
};

/** What the panel buttons show and do. Passed straight through from the agent view. */
export type PanelButtons = {
  panelButtons: PanelButton[];
  crew: CrewMember[];
  /** The chat list beside the conversation: whether it is open, and how to fold it away. */
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  /** The panel layout button (auto, one row, grid), when there are panels to lay out. */
  layoutMenu?: React.ReactNode;
};

/** The chat list's fold button: in a chat's header, and at the top of a new chat. */
export function SidebarToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <Button
      aria-controls="chat-sidebar"
      aria-expanded={open}
      aria-label={open ? "Hide the chat list" : "Show the chat list"}
      onClick={onToggle}
      size="icon-sm"
      title={open ? "Hide chats" : "Show chats"}
      variant="ghost"
    >
      {open ? <PanelLeftCloseIcon /> : <PanelLeftOpenIcon />}
    </Button>
  );
}

type Props = PanelButtons & {
  session: AgentSession;
  parentChat?: AgentSession;
  project?: Project;
  running: boolean;
  connected: boolean;
  modeName: string;
  autoMode: boolean;
  onCycleMode: (step: number) => void;
  onManageModes: () => void;
  onToggleAuto: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
  dragHandle?: { lifted?: boolean; onGrab?: (e: React.PointerEvent) => void; onStep?: (step: -1 | 1) => void };
};

const BADGE_TONES = { brand: "bg-brand text-brand-foreground", muted: "bg-muted text-foreground", faded: "bg-muted/70 text-muted-foreground" } as const;
const Badge = ({ n, tone, title }: { n: number; tone: keyof typeof BADGE_TONES; title?: string }) => (
  <span className={cn("anim-pop absolute -end-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full px-1 font-medium text-[0.6rem] tabular-nums", BADGE_TONES[tone])} title={title}>{n}</span>
);
const Ping = ({ tone = "bg-info" }: { tone?: string }) => <span aria-hidden="true" className={cn("absolute -bottom-0.5 -end-0.5 size-2 rounded-full motion-safe:animate-ping", tone)} />;

export function ChatHeader(p: Props) {
  const { session, dragHandle } = p;
  const [renaming, setRenaming] = useState<string | null>(null);
  const crewMode = Boolean(session.parent_id);
  return (
    <header className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 px-3 py-2 @xl:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
      <div className="flex min-w-0 items-center gap-1.5">
        <SidebarToggle onToggle={p.onToggleSidebar} open={p.sidebarOpen} />
        {dragHandle?.onGrab && (
          <span
            aria-label="Move the chat panel: drag, or use the left and right arrow keys"
            className={cn(
              "hidden size-5 shrink-0 cursor-grab items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring lg:flex",
              dragHandle.lifted && "cursor-grabbing bg-accent",
            )}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") dragHandle.onStep?.(-1);
              else if (e.key === "ArrowRight") dragHandle.onStep?.(1);
            }}
            onPointerDown={dragHandle.onGrab}
            role="button"
            tabIndex={0}
            title="Drag to move the chat"
          >
            <GripVerticalIcon className="size-3.5" />
          </span>
        )}
        {renaming !== null ? (
          <input
            aria-label="Chat title"
            autoFocus
            className="min-w-0 flex-1 rounded-md border bg-background px-2 py-0.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onBlur={() => setRenaming(null)}
            onChange={(e) => setRenaming(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setRenaming(null);
              if (e.key === "Enter" && renaming.trim()) {
                p.onRename(renaming.trim());
                setRenaming(null);
              }
            }}
            value={renaming}
          />
        ) : (
          <span className="flex min-w-0 items-center gap-1.5">
            {p.parentChat && (
              <button className="flex shrink-0 items-center gap-1 rounded-md bg-muted px-1.5 py-0.5 text-muted-foreground text-xs outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => { window.location.hash = `#chat-${p.parentChat!.id}`; }} title={`Delegated by: ${p.parentChat.title}`} type="button">
                <ArrowUpIcon className="size-3" /> <span className="max-w-32 truncate">{p.parentChat.title}</span>
              </button>
            )}
            {p.project && <span className="flex shrink-0 items-center gap-1 text-muted-foreground text-xs"><FolderIcon className="size-3.5 text-brand" />{p.project.name}<span aria-hidden="true">/</span></span>}
            <button className="min-w-0 truncate rounded-sm text-start font-medium text-sm outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setRenaming(session.title)} title="Rename" type="button">
              {session.title}
            </button>
          </span>
        )}
      </div>
      <div
        aria-label="Agent mode"
        className="flex items-center gap-0.5 justify-self-center rounded-full border bg-background/60 p-0.5 shadow-xs/5 backdrop-blur"
        role="group"
        title={crewMode ? "Agent mode (set on the parent conversation)" : "Agent mode"}
      >
        <button aria-label="Previous mode" className="flex size-6 items-center justify-center rounded-full text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => p.onCycleMode(-1)} type="button">
          <ChevronLeftIcon className="size-3.5" />
        </button>
        <button
          aria-label={`Agent mode: ${p.modeName}.${crewMode ? " Set on the parent conversation." : ""} Manage modes`}
          className="min-w-14 max-w-32 truncate rounded-full px-1 text-center font-medium text-xs outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring @xl:max-w-40"
          onClick={p.onManageModes}
          title={crewMode ? "Agent mode (set on the parent conversation)" : "Manage agent modes"}
          type="button"
        >
          {p.modeName}
        </button>
        {!crewMode && (
          <button
            aria-label={p.autoMode ? "Auto mode is on; the mode follows the task" : "The mode is pinned; click to let the task choose"}
            aria-pressed={p.autoMode}
            className={cn("rounded-full px-1.5 py-0.5 font-medium text-[0.6rem] outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring", p.autoMode ? "bg-brand/15 text-brand" : "text-muted-foreground hover:bg-accent")}
            onClick={p.onToggleAuto}
            title={p.autoMode ? "Auto: the mode follows the task. Click to pin this mode." : "Pinned mode. Click to let the task choose again."}
            type="button"
          >
            Auto
          </button>
        )}
        <button aria-label="Next mode" className="flex size-6 items-center justify-center rounded-full text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => p.onCycleMode(1)} type="button">
          <ChevronRightIcon className="size-3.5" />
        </button>
      </div>
      <div className="col-span-full flex min-w-0 flex-wrap items-center justify-end gap-1 justify-self-end @xl:col-span-1">
        {!p.connected && <span className="text-warning-foreground text-xs motion-safe:animate-pulse">Reconnecting…</span>}
        {session.status !== "idle" && <StatusBadge label={SESSION_STATUS[session.status].label} live={p.running} size="sm" tone={SESSION_STATUS[session.status].tone} />}
        {p.layoutMenu}
        {p.panelButtons.map((b) => (
          <Button aria-label={`${b.open ? "Hide" : "Show"} ${b.title}`} aria-pressed={b.open} className="relative" key={b.id} onClick={b.onToggle} size="icon-sm" title={b.title} variant={b.open ? "secondary" : "ghost"}>
            {b.icon}
            {b.badge && <Badge n={b.badge.n} title={b.badge.title} tone={b.badge.tone} />}
            {b.ping && <Ping tone={b.ping} />}
          </Button>
        ))}
        <Button aria-label="Delete chat" disabled={p.running} onClick={p.onDelete} size="icon-sm" variant="ghost">
          <Trash2Icon />
        </Button>
      </div>
    </header>
  );
}
