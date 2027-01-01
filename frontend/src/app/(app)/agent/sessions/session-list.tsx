"use client";

import { ChevronRightIcon, CopyIcon, ExternalLinkIcon, FolderIcon, FolderPlusIcon, PencilIcon, PinIcon, PlusIcon, SearchIcon, Trash2Icon, UsersIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { useProjects, useSessions } from "@/components/agent-events";
import { ConfirmDialog, StatusBadge, Timestamp } from "@/components/kit";
import { copyText } from "@/components/rich/copy-button";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Menu, MenuItem, MenuPopup, MenuSeparator, MenuSub, MenuSubPopup, MenuSubTrigger, MenuTrigger } from "@/components/ui/menu";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { api } from "@/lib/api";
import type { AgentSession, Project } from "@/lib/agent";
import { chatHref } from "@/lib/nav";
import { cn } from "@/lib/utils";
import { ProjectDialog } from "./project-dialog";
import { Orb } from "@/components/orb";

const day = (iso: string) => {
  const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 864e5);
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : days < 7 ? "This week" : "Earlier";
};

const isAgentChat = (s: AgentSession) => s.profile === "worker" || s.profile.startsWith("agent-");

/** An agent's chat, read off its title ("Argonaut: find the best…", or an older one with an emoji in front): its id, its name and
 * what it was asked. The list draws the agent's orb, never an emoji. */
function agentOf(s: AgentSession): { id: string; name: string; task: string } {
  const id = s.profile.startsWith("agent-") ? s.profile.slice(6) : "worker";
  const name = id.replace(/^./, (c) => c.toUpperCase());
  const titled = /^(?:\S+\s+)?([^:]{1,24}):\s*([\s\S]*)$/.exec(s.title);
  if (titled && titled[1]) return { id, name, task: titled[2] ?? "" };
  const sub = /^Subtask:\s*([\s\S]*)$/.exec(s.title);
  return { id, name, task: sub?.[1] ?? s.title };
}

type Crew = { count: number; working: number; waiting: number; open: boolean; onToggle: () => void };

/** Right-click (or the keyboard's menu key) opens a menu right where you clicked. */
function useContextMenu() {
  const [point, setPoint] = useState<{ x: number; y: number } | null>(null);
  return {
    open: point !== null,
    onContextMenu: (e: React.MouseEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setPoint({ x: e.clientX, y: e.clientY });
    },
    setOpen: (open: boolean) => !open && setPoint(null),
    anchor: point && <MenuTrigger nativeButton={false} render={<span aria-hidden="true" className="pointer-events-none fixed size-px" style={{ left: point.x, top: point.y }} />} />,
  };
}

type Props = { active: number | "new"; onSelect: (id: number) => void; onNewChat: (projectId: number | null) => void; onRemoved: (id: number) => void };

export function SessionList({ active, onSelect, onNewChat, onRemoved }: Props) {
  const sessions = useSessions();
  const projects = useProjects();
  const [query, setQuery] = useState("");
  const [renaming, setRenaming] = useState<number | null>(null);
  const [deleting, setDeleting] = useState<AgentSession | null>(null);
  const [projectDialog, setProjectDialog] = useState<{ target: Project | "new"; moveChat?: number } | null>(null);
  const [removingProject, setRemovingProject] = useState<Project | null>(null);
  const [dropOn, setDropOn] = useState<number | "none" | null>(null);

  const q = query.trim().toLowerCase();
  // Agent chats (the crew a chat delegated to) sit under the chat that started them instead of in the list.
  const known = useMemo(() => new Set(sessions.map((s) => s.id)), [sessions]);
  const childrenOf = (id: number) => sessions.filter((c) => c.parent_id === id).sort((a, b) => a.id - b.id);
  const visible = useMemo(() => {
    const hit = (s: AgentSession) => s.title.toLowerCase().includes(q);
    // A scheduled run lives in the navbar calendar, as on the phone (docs/41): listed only while it is open, or when a search finds it.
    const run = (s: AgentSession) => s.job_id != null && s.id !== active && !q;
    return sessions.filter((s) => !run(s) && !(s.parent_id !== null && known.has(s.parent_id)) && (!q || hit(s) || sessions.some((c) => c.parent_id === s.id && hit(c))));
  }, [sessions, q, known, active]);
  // Agent chats whose parent is gone (deleted, or older than the parent link) are not mixed into the list: they get their own folded group.
  const orphans = q ? [] : visible.filter(isAgentChat);
  const main = q ? visible : visible.filter((s) => !isAgentChat(s));
  // A chat that is working or waiting for you (or whose agents are) comes to the top, wherever it normally lives.
  const busy = (s: AgentSession) => s.status !== "idle" || childrenOf(s.id).some((c) => c.status !== "idle");
  // Scheduled runs reach here only when open or searched for, and get their own group so they never mix with the chats.
  const runs = main.filter((s) => s.job_id != null);
  const chats = main.filter((s) => s.job_id == null);
  const attention = chats.filter(busy).sort((a, b) => Number(b.status === "waiting") - Number(a.status === "waiting"));
  const calm = chats.filter((s) => !busy(s));

  const pinned = calm.filter((s) => s.pinned && s.project_id === null);
  const byProject = (id: number) => calm.filter((s) => s.project_id === id).sort((a, b) => Number(b.pinned) - Number(a.pinned));
  const ungrouped: { label: string; items: AgentSession[] }[] = [];
  for (const s of calm.filter((x) => !x.pinned && x.project_id === null)) {
    const label = day(s.updated_at);
    const bucket = ungrouped.find((g) => g.label === label);
    if (bucket) bucket.items.push(s);
    else ungrouped.push({ label, items: [s] });
  }
  const [agentChatsOpen, setAgentChatsOpen] = useLocalSetting<"open" | "closed">("agent-chats", "closed");

  const patch = async (id: number, body: Record<string, unknown>, done?: string) => {
    try {
      await api(`/agent/sessions/${id}`, { method: "PATCH", body });
      if (done) notify(done);
    } catch (error) {
      fail(error);
    }
  };
  const move = (chatId: number, projectId: number | null) => {
    const name = projects.find((p) => p.id === projectId)?.name;
    void patch(chatId, { project_id: projectId }, projectId === null ? "Moved out of its project" : `Moved to ${name}`);
  };

  const row = (s: AgentSession, i: number, indent: boolean, child = false, crew?: Crew) => (
    <ChatRow
      active={active === s.id}
      child={child}
      crew={crew}
      index={i}
      indent={indent}
      key={s.id}
      onDelete={() => setDeleting(s)}
      onMove={(projectId) => move(s.id, projectId)}
      onNewProject={() => setProjectDialog({ target: "new", moveChat: s.id })}
      onPin={() => void patch(s.id, { pinned: !s.pinned })}
      onRename={(title) => {
        setRenaming(null);
        if (title && title !== s.title) void patch(s.id, { title });
      }}
      onSelect={() => onSelect(s.id)}
      onStartRename={() => setRenaming(s.id)}
      projects={projects}
      renaming={renaming === s.id}
      session={s}
    />
  );
  const rows = (items: AgentSession[], indent = false) =>
    items.map((s, i) => {
      const kids = childrenOf(s.id);
      return kids.length ? <Thread active={active} key={s.id} kids={kids} parent={s} render={(x, c, crew) => row(x, c ? 0 : i, indent, c, crew)} /> : row(s, i, indent);
    });

  const drop = (target: number | null) => (event: React.DragEvent) => {
    event.preventDefault();
    setDropOn(null);
    const id = Number(event.dataTransfer.getData("text/chat-id"));
    if (id) move(id, target);
  };

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="flex gap-2">
        <Button className="flex-1" onClick={() => onNewChat(null)} variant="outline">
          <PlusIcon /> New chat
        </Button>
        <Button aria-label="New project" onClick={() => setProjectDialog({ target: "new" })} size="icon" variant="outline">
          <FolderPlusIcon />
        </Button>
      </div>
      {sessions.length > 4 && (
        <label className="relative">
          <SearchIcon className="pointer-events-none absolute start-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <input aria-label="Search chats" className="h-8 w-full rounded-lg border bg-background ps-8 pe-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring" onChange={(e) => setQuery(e.target.value)} placeholder="Search chats" value={query} />
        </label>
      )}

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pe-1">
        {runs.length > 0 && (
          <section aria-label="Scheduled runs" className="flex flex-col gap-0.5">
            <h2 className={HEADING}>Scheduled run{runs.length > 1 ? "s" : ""}</h2>
            {rows(runs)}
          </section>
        )}
        {attention.length > 0 && (
          <section aria-label="Active now" className="flex flex-col gap-0.5">
            <h2 className={HEADING}>Active now · {attention.length}</h2>
            {rows(attention)}
          </section>
        )}

        {pinned.length > 0 && (
          <section aria-label="Pinned" className="flex flex-col gap-0.5">
            <h2 className={HEADING}>Pinned</h2>
            {rows(pinned)}
          </section>
        )}

        {(projects.length > 0 || !q) && (
          <section aria-label="Projects" className="flex flex-col gap-0.5">
            <h2 className={HEADING}>Projects</h2>
            {projects.length === 0 && (
              <button className="mx-1 flex items-center gap-2 rounded-lg px-2 py-1.5 text-start text-muted-foreground text-xs outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setProjectDialog({ target: "new" })} title="Group related chats and give them shared instructions" type="button">
                <FolderPlusIcon className="size-3.5" /> Create a project
              </button>
            )}
            {projects.map((p) => (
              <ProjectGroup
                chats={byProject(p.id)}
                dropping={dropOn === p.id}
                forceOpen={!!q}
                key={p.id}
                onDelete={() => setRemovingProject(p)}
                onDrop={drop(p.id)}
                onDropOver={(on) => setDropOn(on ? p.id : null)}
                onEdit={() => setProjectDialog({ target: p })}
                onNewChat={() => onNewChat(p.id)}
                project={p}
                rows={rows(byProject(p.id), true)}
              />
            ))}
          </section>
        )}

        <div className={cn("flex flex-col gap-3 rounded-lg motion-control", dropOn === "none" && "bg-brand-soft ring-1 ring-brand")} onDragLeave={() => setDropOn(null)} onDragOver={(e) => { e.preventDefault(); setDropOn("none"); }} onDrop={drop(null)}>
          {ungrouped.map((g) => (
            <section aria-label={g.label} className="flex flex-col gap-0.5" key={g.label}>
              <h2 className={HEADING}>{g.label}</h2>
              {rows(g.items)}
            </section>
          ))}
        </div>

        {orphans.length > 0 && (
          <section aria-label="Agent chats" className="flex flex-col gap-0.5">
            <button aria-expanded={agentChatsOpen === "open"} className={cn(HEADING, "flex items-center gap-1 rounded-md text-start outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring")} onClick={() => setAgentChatsOpen(agentChatsOpen === "open" ? "closed" : "open")} type="button">
              <ChevronRightIcon className={cn("size-3 motion-control", agentChatsOpen === "open" && "rotate-90")} />
              Agent chats · {orphans.length}
            </button>
            {agentChatsOpen === "open" && orphans.map((s, i) => row(s, i, false, true))}
          </section>
        )}

        {sessions.length > 0 && !q && <p className="px-3 pb-1 text-muted-foreground text-xs">Right-click a chat or project for options. Drag a chat onto a project to move it.</p>}
        {q && visible.length === 0 && <p className="px-3 text-muted-foreground text-sm">No chats match “{query}”.</p>}
      </div>

      <ProjectDialog
        onClose={() => setProjectDialog(null)}
        onSaved={(project) => {
          const chat = projectDialog?.moveChat;
          setProjectDialog(null);
          if (chat) move(chat, project.id);
          else notify(projectDialog?.target === "new" ? `Project “${project.name}” created` : "Project saved");
        }}
        target={projectDialog?.target ?? null}
      />
      <ConfirmDialog
        confirmLabel="Delete chat"
        description="The conversation and any agents it started are removed for good. The browser and your sign-ins are not affected."
        destructive
        facts={deleting ? [{ label: "Chat", value: deleting.title }] : undefined}
        onConfirm={async () => {
          if (!deleting) return;
          try {
            await api(`/agent/sessions/${deleting.id}`, { method: "DELETE" });
            onRemoved(deleting.id);
            notify("Chat deleted");
          } catch (error) {
            fail(error, "Could not delete the chat");
          }
        }}
        onOpenChange={(open) => !open && setDeleting(null)}
        open={deleting !== null}
        title="Delete chat"
      />
      <ConfirmDialog
        confirmLabel="Delete project"
        description="The project and its instructions are removed. Its chats are kept and move back to your chat list."
        destructive
        facts={removingProject ? [{ label: "Project", value: removingProject.name }, { label: "Chats kept", value: String(sessions.filter((s) => s.project_id === removingProject.id).length) }] : undefined}
        onConfirm={async () => {
          if (!removingProject) return;
          try {
            await api(`/projects/${removingProject.id}`, { method: "DELETE" });
            notify("Project deleted");
          } catch (error) {
            fail(error, "Could not delete the project");
          }
        }}
        onOpenChange={(open) => !open && setRemovingProject(null)}
        open={removingProject !== null}
        title="Delete project"
      />
    </div>
  );
}

const HEADING = "px-3 font-medium text-[0.68rem] text-muted-foreground uppercase tracking-wide";

function ProjectGroup({ project, chats, rows, forceOpen, dropping, onDrop, onDropOver, onNewChat, onEdit, onDelete }: {
  project: Project; chats: AgentSession[]; rows: React.ReactNode; forceOpen: boolean; dropping: boolean;
  onDrop: (e: React.DragEvent) => void; onDropOver: (over: boolean) => void; onNewChat: () => void; onEdit: () => void; onDelete: () => void;
}) {
  const [state, setState] = useLocalSetting<"open" | "closed">(`project-${project.id}`, "open");
  const menu = useContextMenu();
  const open = forceOpen || state === "open";
  if (forceOpen && chats.length === 0) return null;
  return (
    <div className={cn("rounded-lg motion-control", dropping && "bg-brand-soft ring-1 ring-brand")} onDragLeave={() => onDropOver(false)} onDragOver={(e) => { e.preventDefault(); onDropOver(true); }} onDrop={onDrop}>
      <div className="group relative flex items-center" onContextMenu={menu.onContextMenu}>
        <button aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-1.5 rounded-lg px-2 py-1.5 text-start text-sm outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setState(open ? "closed" : "open")} type="button">
          <ChevronRightIcon className={cn("size-3.5 shrink-0 text-muted-foreground motion-control", open && "rotate-90")} />
          <FolderIcon className="size-4 shrink-0 text-brand" />
          <span className="min-w-0 flex-1 truncate font-medium">{project.name}</span>
          <span className="text-muted-foreground text-xs tabular-nums">{chats.length}</span>
        </button>
        <Menu onOpenChange={menu.setOpen} open={menu.open}>
          {menu.anchor}
          <MenuPopup align="start">
            <MenuItem onClick={onNewChat}><PlusIcon /> New chat in project</MenuItem>
            <MenuItem onClick={onEdit}><PencilIcon /> Edit name and instructions</MenuItem>
            <MenuSeparator />
            <MenuItem onClick={onDelete} variant="destructive"><Trash2Icon /> Delete project</MenuItem>
          </MenuPopup>
        </Menu>
      </div>
      <div className={cn("grid transition-[grid-template-rows] duration-300 ease-out", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
        <div className="overflow-hidden">
          {chats.length === 0 ? <p className="ms-7 py-1 text-muted-foreground text-xs">Empty. Drop a chat here or start one.</p> : rows}
        </div>
      </div>
    </div>
  );
}

/** The control on the left of a chat that has agents: fold or unfold them, with an icon, how many there are and whether any is busy. */
function CrewToggle({ crew }: { crew: Crew }) {
  const label = `${crew.count} agent${crew.count === 1 ? "" : "s"}${crew.waiting ? `, ${crew.waiting} need${crew.waiting === 1 ? "s" : ""} you` : crew.working ? `, ${crew.working} working` : ""}`;
  return (
    <button
      aria-expanded={crew.open}
      aria-label={`${crew.open ? "Hide" : "Show"} ${label}`}
      className="relative z-10 flex h-6 shrink-0 items-center gap-0.5 rounded-md bg-muted/70 pe-1.5 ps-0.5 text-[0.7rem] text-muted-foreground outline-none motion-control hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      onClick={(e) => {
        e.stopPropagation();
        crew.onToggle();
      }}
      title={label}
      type="button"
    >
      <ChevronRightIcon className={cn("size-3.5 motion-control", crew.open && "rotate-90")} />
      <UsersIcon className="size-3" />
      <span className="tabular-nums">{crew.count}</span>
      {crew.waiting > 0 ? <span aria-hidden="true" className="ms-0.5 size-1.5 rounded-full bg-warning motion-safe:animate-pulse" /> : crew.working > 0 ? <span aria-hidden="true" className="ms-0.5 size-1.5 rounded-full bg-info motion-safe:animate-pulse" /> : null}
    </button>
  );
}

/** A chat and its agents: the agents fold under it. Open by themselves while any is busy (or you are inside one); your choice is remembered. */
function Thread({ parent, kids, active, render }: { parent: AgentSession; kids: AgentSession[]; active: number | "new"; render: (s: AgentSession, child: boolean, crew?: Crew) => React.ReactNode }) {
  const [pref, setPref] = useLocalSetting<"auto" | "open" | "closed">(`crew-${parent.id}`, "auto");
  const working = kids.filter((k) => k.status === "running").length;
  const waiting = kids.filter((k) => k.status === "waiting").length;
  const open = pref === "open" || (pref === "auto" && (working + waiting > 0 || kids.some((k) => k.id === active)));
  return (
    <div>
      {render(parent, false, { count: kids.length, working, waiting, open, onToggle: () => setPref(open ? "closed" : "open") })}
      <div className={cn("grid transition-[grid-template-rows] duration-300 ease-out", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
        <div className="overflow-hidden">
          <div className="flex flex-col gap-px">{kids.map((k) => render(k, true))}</div>
        </div>
      </div>
    </div>
  );
}

function ChatRow({ session, active, child = false, crew, index, indent, renaming, projects, onSelect, onPin, onStartRename, onRename, onMove, onNewProject, onDelete }: {
  session: AgentSession; active: boolean; child?: boolean; crew?: Crew; index: number; indent: boolean; renaming: boolean; projects: Project[];
  onSelect: () => void; onPin: () => void; onStartRename: () => void; onRename: (title: string) => void; onMove: (projectId: number | null) => void; onNewProject: () => void; onDelete: () => void;
}) {
  const menu = useContextMenu();
  const [title, setTitle] = useState(session.title);
  // The address the app itself uses for a chat: /agent#chat-<id>, so the link opens this conversation in another tab or window.
  const copyLink = async () => {
    const url = `${window.location.origin}${chatHref(session.id)}`;
    if (await copyText(url)) notify("Chat link copied");
    else fail("Could not copy the link", "Clipboard unavailable");
  };
  const who = child ? agentOf(session) : null;
  const status = session.status === "idle" ? null : <StatusBadge label={session.status === "running" ? "Working" : "Needs you"} live={session.status === "running"} size="sm" tone={session.status === "running" ? "info" : "warning"} />;
  return (
    <div
      className={cn(
        "anim-rise group relative flex items-center gap-1.5 rounded-lg motion-control hover:bg-accent",
        child ? "ms-6 border-s py-1 ps-2 pe-2 text-xs" : "py-1.5 ps-2 pe-2 text-sm",
        indent && "ms-4",
        child && indent && "ms-10",
        active && "bg-accent",
      )}
      draggable={!renaming}
      onContextMenu={menu.onContextMenu}
      onDragStart={(e) => { e.dataTransfer.setData("text/chat-id", String(session.id)); e.dataTransfer.effectAllowed = "move"; }}
      style={{ "--d": `${Math.min(index, 8) * 35}ms` } as React.CSSProperties}
    >
      {crew && <CrewToggle crew={crew} />}
      {renaming ? (
        <input
          aria-label="Chat title"
          autoFocus
          className="relative z-10 min-w-0 flex-1 rounded-md border bg-background px-2 py-0.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onBlur={() => onRename(title.trim())}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") onRename(title.trim()); if (e.key === "Escape") onRename(session.title); }}
          onFocus={(e) => e.currentTarget.select()}
          value={title}
        />
      ) : who ? (
        <button className="flex min-w-0 flex-1 items-baseline gap-1.5 rounded-sm text-start outline-none after:absolute after:inset-0 focus-visible:ring-2 focus-visible:ring-ring" onClick={onSelect} title={session.title} type="button">
          <Orb className="self-center" id={who.id} size={14} still />
          <span className="shrink-0 font-medium">{who.name}</span>
          <span className="min-w-0 truncate text-muted-foreground">{who.task}</span>
        </button>
      ) : (
        <button className="min-w-0 flex-1 truncate rounded-sm text-start font-medium outline-none after:absolute after:inset-0 focus-visible:ring-2 focus-visible:ring-ring" onClick={onSelect} title={session.title} type="button">
          {session.pinned && <PinIcon className="me-1 inline size-3 -translate-y-px fill-current text-brand" />}
          {session.title}
        </button>
      )}
      <span className="relative z-10 flex shrink-0 items-center gap-1.5 text-muted-foreground text-xs">
        {session.title.startsWith("WhatsApp ·") && <span className="rounded-full bg-brand/10 px-1.5 py-px font-medium text-[10px] text-brand">WhatsApp</span>}
        {status ?? (child ? <span className="text-[0.65rem]"><Timestamp iso={session.updated_at} /></span> : <Timestamp iso={session.updated_at} />)}
      </span>
      <Menu onOpenChange={menu.setOpen} open={menu.open}>
        {menu.anchor}
        <MenuPopup align="start" className="w-52">
          <MenuItem onClick={onPin}><PinIcon /> {session.pinned ? "Unpin" : "Pin to top"}</MenuItem>
          <MenuItem onClick={onStartRename}><PencilIcon /> Rename</MenuItem>
          <MenuItem onClick={() => void copyLink()}><CopyIcon /> Copy chat link</MenuItem>
          <MenuItem onClick={() => window.open(chatHref(session.id), "_blank", "noopener,noreferrer")}><ExternalLinkIcon /> Open in new tab</MenuItem>
          <MenuSeparator />
          <MenuSub>
            <MenuSubTrigger><FolderIcon /> Move to project</MenuSubTrigger>
            <MenuSubPopup className="w-48">
              {projects.map((p) => (
                <MenuItem disabled={session.project_id === p.id} key={p.id} onClick={() => onMove(p.id)}>
                  <FolderIcon /> {p.name}
                </MenuItem>
              ))}
              {projects.length > 0 && <MenuSeparator />}
              {session.project_id !== null && <MenuItem onClick={() => onMove(null)}>No project</MenuItem>}
              <MenuItem onClick={onNewProject}><FolderPlusIcon /> New project…</MenuItem>
            </MenuSubPopup>
          </MenuSub>
          <MenuSeparator />
          <MenuItem onClick={onDelete} variant="destructive"><Trash2Icon /> Delete chat</MenuItem>
        </MenuPopup>
      </Menu>
    </div>
  );
}
