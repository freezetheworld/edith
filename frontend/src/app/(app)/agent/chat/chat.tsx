"use client";

import { AlertTriangleIcon, ArrowDownIcon, FolderIcon, RefreshCwIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useAgentActions, useChatMessages, useConnected, useHasMore, useProjects, useRoute, useSessions } from "@/components/agent-events";
import { useTypewriter } from "@/components/animated-text";
import { ConfirmDialog } from "@/components/kit";
import type { ProviderChoice } from "@/components/provider-select";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { type AgentActivity, type AgentSession, type Autonomy, type CrewSize, type Lane, PLACEHOLDERS, type Reasoning, type SlashCommand } from "@/lib/agent";
import { endedOnBudget, stepMeter, turnSteps } from "@/lib/budget";
import { findCommand } from "@/lib/commands";
import type { ModelInfo } from "@/lib/providers";
import { cn } from "@/lib/utils";
import { Composer } from "../composer/composer";
import type { AgentModeDraft } from "../modes/modes";
import { ModesDialog } from "../modes/modes-dialog";
import { BudgetStrip } from "./budget-strip";
import { ChatHeader, type PanelButtons, SidebarToggle } from "./chat-header";
import { GoalBanner } from "./goal-banner";
import type { MessageHandlers } from "./message";
import { MessageList, useCrewSteps } from "./message-list";
import { Starters } from "./starters";


type Props = PanelButtons & {
  sessionId: number | null;
  onCreated: (id: number) => void;
  onDeleted: () => void;
  projectId: number | null;
  modes: AgentModeDraft[];
  onModesChanged: () => Promise<unknown>;
  /** Model calls of this chat (and its crew), shared with the Tools panel: the context meter reads this chat's last one. */
  activity?: AgentActivity | null;
  /** The chat is one of the dashboard's panels: its header is the drag handle, but it can never be closed. */
  dragHandle?: { lifted?: boolean; onGrab?: (e: React.PointerEvent) => void; onStep?: (step: -1 | 1) => void };
};

function notePath(title: string) {
  const name = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "note";
  return `notes/${new Date().toISOString().slice(0, 10)}-${name}-${Math.random().toString(36).slice(2, 5)}.md`;
}

const NO_MESSAGES: never[] = [];

export function Chat(props: Props) {
  const { sessionId, onCreated, onDeleted, crew, projectId, modes, onModesChanged, activity, dragHandle } = props;
  const sessions = useSessions();
  const projects = useProjects();
  const connected = useConnected();
  const { openSession, loadEarlier, applySession, keep, unwatch } = useAgentActions();
  const stored = useChatMessages(sessionId);
  const messages = stored ?? NO_MESSAGES;
  const hasMore = useHasMore(sessionId);
  const liveRoute = useRoute(sessionId);
  const session = sessions.find((s) => s.id === sessionId);
  const running = session?.status === "running";
  const lastVia = useMemo(() => [...messages].reverse().find((m) => m.kind === "assistant" && m.data.via)?.data.via, [messages]);
  // What is really answering: the provider the router is using right now, else the one behind the last reply.
  const answering = running && liveRoute?.provider ? { provider: liveRoute.provider, model: liveRoute.model, running: true, trains: liveRoute.trains } : lastVia ? { provider: lastVia.provider, model: lastVia.model, running: false, trains: lastVia.trains } : undefined;
  // A speed model can batched-read for a long time without editing; say so while the chat is still cheap to switch.
  const weakModel = /mercury|flash-lite/i.test(answering?.model ?? "");
  const project = projects.find((p) => p.id === (session ? session.project_id : projectId));
  const commands = useApi<SlashCommand[]>("/agent/commands");
  const about = useApi<{ has_provider: boolean; charter_customized: boolean }>(session ? null : "/about");

  const [draft, setDraft] = useState("");
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const [choice, setChoice] = useState<ProviderChoice>({ providerId: null, model: "" });
  const [autonomy, setAutonomy] = useState<Autonomy | null>(null); // null = not changed here: use the mode you last chose
  const [crewSize, setCrewSize] = useState<CrewSize | null>(null); // same: the size you last chose
  const [reasoning, setReasoning] = useState<Reasoning | null>(null); // same: the model's default unless changed here
  const lastMode = useApi<{ autonomy: Autonomy; crew_size: CrewSize }>("/agent/default-autonomy");
  const [sending, setSending] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [raw, setRaw] = useState<ReadonlySet<number>>(new Set());
  const [modesOpen, setModesOpen] = useState(false);
  const defaultMode = modes.find((m) => m.isDefault) ?? modes[0];
  // The real mode of this conversation: for a crew member, the parent conversation's mode; otherwise the chat's own
  // mode, resolved from the profile when mode_id is missing (old chats and API-created ones).
  const modeParent = session?.parent_id ? sessions.find((s) => s.id === session.parent_id) : undefined;
  const modeSource = session?.parent_id ? modeParent ?? session : session;
  const modeChange = useRef<Promise<void> | null>(null); // a send waits for an in-flight mode switch
  const activeMode =
    (modeSource?.mode ? modes.find((m) => m.id === modeSource.mode!.id) : undefined) ??
    modes.find((m) => m.profileId === modeSource?.profile) ??
    defaultMode;
  const modeName = activeMode?.name ?? modeSource?.mode?.name ?? "EDITH";
  const modeTarget = session?.parent_id ? modeParent : session;
  const autoMode = modeTarget?.auto_mode ?? true;

  const [atBottom, setAtBottom] = useState(true);
  const atBottomRef = useRef(true);
  const scroller = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ h: 0, dock: 0 }); // visible chat height and the floating input's height, to size the empty space under the last turn
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (sessionId && !stored) void openSession(sessionId).catch(() => undefined);
  }, [sessionId, stored, openSession]);
  // This chat left the screen (the Chat is keyed by its id): stop refreshing it on every reconnect.
  useEffect(() => {
    if (!sessionId) return;
    keep(sessionId);
    return () => unwatch(sessionId);
  }, [sessionId, keep, unwatch]);

  // Sizes change every frame while panels slide: measure once per frame, and only store a real change.
  useEffect(() => {
    const box = scroller.current;
    const bar = dock.current;
    if (!box || !bar) return;
    let frame = 0;
    const measure = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setView((v) => (v.h === box.clientHeight && v.dock === bar.offsetHeight ? v : { h: box.clientHeight, dock: bar.offsetHeight })));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    observer.observe(bar);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, []);

  useEffect(() => {
    const fill = (e: Event) => {
      setDraft((e as CustomEvent<string>).detail);
      input.current?.focus();
    };
    window.addEventListener("edith:draft", fill);
    return () => window.removeEventListener("edith:draft", fill);
  }, []);

  // Follow the end of the chat while you are at the bottom: content growing (streamed words, a new step) scrolls once per
  // frame; a new message glides. An empty chat starts at the top.
  useEffect(() => {
    atBottomRef.current = atBottom;
  }, [atBottom]);
  const hasSession = Boolean(session);
  useEffect(() => {
    const box = scroller.current;
    const inner = content.current;
    if (!box || !inner) return;
    if (!hasSession) {
      box.scrollTo({ top: 0 });
      return;
    }
    let frame = 0;
    const follow = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (atBottomRef.current) box.scrollTo({ top: box.scrollHeight });
      });
    };
    follow();
    const observer = new ResizeObserver(follow);
    observer.observe(inner);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [hasSession]);
  const count = useRef(0);
  useLayoutEffect(() => {
    const el = scroller.current;
    const grew = messages.length > count.current && count.current > 0;
    count.current = messages.length;
    if (el && atBottom && hasSession) el.scrollTo({ top: el.scrollHeight, behavior: grew ? "smooth" : "auto" });
  }, [messages.length, atBottom, hasSession]);

  const shown: ProviderChoice = session ? { providerId: session.provider_id, model: session.model } : choice;
  const shownAutonomy: Autonomy = session?.autonomy ?? autonomy ?? lastMode.data?.autonomy ?? "ask";
  const shownCrewSize: CrewSize = session?.crew_size ?? crewSize ?? lastMode.data?.crew_size ?? 4;
  const shownReasoning: Reasoning = session?.reasoning ?? reasoning ?? "";
  // The context window belongs to the model that will answer. Auto has none pinned until its first route event arrives.
  const shownProviderId = shown.providerId ?? liveRoute?.provider_id ?? null;
  const shownModel = shown.model || liveRoute?.model || "";
  const infoQuery = new URLSearchParams();
  if (shownProviderId != null) infoQuery.set("provider_id", String(shownProviderId));
  if (shownModel) infoQuery.set("model", shownModel);
  if (sessionId) infoQuery.set("session_id", String(sessionId));
  const modelInfo = useApi<ModelInfo>(`/providers/model-info?${infoQuery}`);

  const changeFor = async (target: AgentSession, patch: Partial<AgentSession>) => {
    try {
      // Autonomy and crew size changed on an open chat are that chat's own; the new-chat default is what you pick before starting one.
      const updated = await api<AgentSession>(`/agent/sessions/${target.id}?remember_default=false`, { method: "PATCH", body: patch });
      applySession(updated); // the chip and picker follow the server's answer at once, not only the event stream
    } catch (error) {
      fail(error);
    }
  };
  const change = async (patch: Partial<AgentSession>) => {
    if (session) await changeFor(session, patch);
  };
  const applyMode = (id: number) => {
    if (!modeTarget) return;
    const pending = changeFor(modeTarget, { mode_id: id });
    modeChange.current = pending;
    void pending.finally(() => {
      if (modeChange.current === pending) modeChange.current = null;
    });
  };
  const cycleMode = (step: number) => {
    if (!activeMode || !modeTarget) return;
    const index = modes.findIndex((m) => m.id === activeMode.id);
    const next = modes[(index + step + modes.length) % modes.length];
    if (next) applyMode(next.id);
  };

  const send = async (text: string, lane?: Lane) => {
    const match = /^\/([a-z-]+)(?:\s+([\s\S]*))?$/.exec(text.trim());
    const command = match?.[1];
    const args = (match?.[2] ?? "").trim();
    if (command === "new") {
      setDraft("");
      onCreated(0);
      return;
    }
    // /model and /provider open the existing provider/model popup rather than sending text.
    if ((command === "model" || command === "provider") && !args) {
      setDraft("");
      setModelPickerOpen(true);
      return;
    }
    if (session?.sealed && !command) {
      notify("This chat is sealed at its token ceiling. Start a fresh chat to continue.");
      return;
    }
    // While she works, words are welcome and so are read-only commands and side notes; the rest wait.
    const meta = findCommand(commands.data ?? [], command);
    if (!text.trim() || sending || (running && command && command !== "stop" && !meta?.running)) return;
    if (modeChange.current) await modeChange.current; // never send a question before the mode switch it follows is saved
    setAtBottom(true); // a message you send always brings the chat back to the end
    const isCompacting = command === "compact";
    if (isCompacting) setCompacting(true);
    setSending(true);
    try {
      let id = sessionId;
      if (id === null) {
        const created = await api<AgentSession>("/agent/sessions", { method: "POST", body: { provider_id: choice.providerId, model: choice.model, autonomy: autonomy ?? undefined, crew_size: crewSize ?? undefined, reasoning: shownReasoning || undefined, mode_id: activeMode?.id, project_id: projectId } });
        id = created.id;
        await openSession(id).catch(() => undefined); // list it now rather than waiting for the event stream
      }
      await api(`/agent/sessions/${id}/messages`, { method: "POST", body: running && command !== "stop" ? { text, lane: lane ?? "steer" } : { text } });
      setDraft("");
      if (sessionId === null) onCreated(id);
      input.current?.focus();
    } catch (error) {
      fail(error, "Could not send");
    } finally {
      setSending(false);
      if (isCompacting) setCompacting(false);
    }
  };

  const post = async (path: string, body?: unknown) => {
    try {
      await api(`/agent/sessions/${sessionId}${path}`, { method: "POST", body });
    } catch (error) {
      fail(error);
    }
  };

  const saveNote = async (text: string) => {
    const path = notePath(session?.title ?? "note");
    try {
      await api("/vault/file", { method: "PUT", body: { path, content: text } });
      notify(`Saved to ${path}`);
    } catch (error) {
      fail(error, "Could not save the note");
    }
  };

  const attach = async (picked: File[]) => {
    const files = picked.filter((f) => /\.(md|txt|csv|json|log)$/i.test(f.name) || f.type.startsWith("text/"));
    if (!files.length) return;
    const parts = await Promise.all(files.map(async (f) => `\`${f.name}\`:\n\`\`\`\n${(await f.text()).slice(0, 20000)}\n\`\`\``));
    setDraft((d) => `${d}${d ? "\n\n" : ""}${parts.join("\n\n")}`);
    input.current?.focus();
  };

  // The messages get one set of callbacks for the life of this chat, so a finished message never re-renders because the
  // chat around it did. They read the latest closures through a ref.
  const latest = useRef({ post, send, saveNote, messages, sessionId });
  useLayoutEffect(() => {
    latest.current = { post, send, saveNote, messages, sessionId };
  });
  const handlers = useMemo<MessageHandlers>(
    () => ({
      decide: (m, approve) => latest.current.post(`/approvals/${m.id}`, { approve }),
      mail: (m, patch) => api(`/agent/sessions/${latest.current.sessionId}/messages/${m.id}`, { method: "PATCH", body: patch }).then(() => undefined, (error) => fail(error)),
      edit: (text) => {
        setDraft(text);
        input.current?.focus();
      },
      retry: () => {
        const lastUser = [...latest.current.messages].reverse().find((m) => m.kind === "user" && !m.data.auto);
        if (lastUser) void latest.current.send(String(lastUser.data.display ?? lastUser.content));
      },
      save: (text) => void latest.current.saveNote(text),
      toggleRaw: (id) =>
        setRaw((r) => {
          const next = new Set(r);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          return next;
        }),
      clearTaint: () => void latest.current.post("/clear-taint"),
    }),
    [setDraft, setRaw], // state setters: stable, so the handlers are made once
  );

  const stepOf = useCrewSteps(messages);
  const liveCrew = crew.filter((m) => stepOf(m) === undefined);
  const ghost = useTypewriter(PLACEHOLDERS, !session && !draft);
  const gap = view.dock + 32; // the input plus the breathing room above it

  return (
    <section className="@container flex min-h-[32rem] min-w-0 flex-1 flex-col overflow-hidden lg:min-h-0">
      {!session && (
        <div className="flex items-center px-3 py-2">
          <SidebarToggle onToggle={props.onToggleSidebar} open={props.sidebarOpen} />
        </div>
      )}
      {session && (
        <ChatHeader
          {...props}
          autoMode={autoMode}
          connected={connected}
          dragHandle={dragHandle}
          modeName={modeName}
          onCycleMode={cycleMode}
          onDelete={() => setDeleting(true)}
          onManageModes={() => { void onModesChanged().finally(() => setModesOpen(true)); }}
          onRename={(title) => void change({ title })}
          onToggleAuto={() => { if (modeTarget) void changeFor(modeTarget, { auto_mode: !autoMode }); }}
          parentChat={modeParent}
          project={project}
          running={running}
          session={session}
        />
      )}

      {session?.sealed && (
        <div className="mx-3 mb-1 flex items-center gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning-foreground">
          <AlertTriangleIcon className="size-4 shrink-0" />
          <span className="min-w-0 flex-1">This chat reached its token ceiling and is sealed. The handoff above is the state.</span>
          <Button onClick={() => onCreated(0)} size="xs" variant="outline">Start a fresh chat</Button>
        </div>
      )}
      {weakModel && !session?.sealed && (
        <div className="mx-3 mb-1 flex items-center gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-1.5 text-xs text-warning-foreground">
          <AlertTriangleIcon className="size-3.5 shrink-0" />
          <span className="min-w-0 flex-1">{answering?.model} is a speed model; coding may loop or skip edits.</span>
          <Button onClick={() => setModelPickerOpen(true)} size="xs" variant="outline">Switch model</Button>
        </div>
      )}
      {session && <GoalBanner onSend={(text) => void send(text)} running={running} session={session} />}

      <div className="relative min-h-0 flex-1">
        <div
          className="flex h-full flex-col gap-3 overflow-y-auto px-3 pt-4"
          style={{ paddingBottom: gap }}
          onScroll={(e) => setAtBottom(e.currentTarget.scrollHeight - e.currentTarget.scrollTop - e.currentTarget.clientHeight < 80)}
          ref={scroller}
          role="log"
        >
          <div className={cn("mx-auto flex w-full flex-1 flex-col gap-3", session ? "max-w-3xl" : "max-w-6xl")} ref={content}>
            {!session && (
              <div className="m-auto flex w-full flex-col items-center gap-6 py-4">
                <div className="relative flex w-full max-w-md flex-col items-center gap-3 text-center">
                  {project && <span className="anim-pop relative flex w-fit items-center gap-1.5 rounded-full border bg-brand-soft px-3 py-1 text-xs"><FolderIcon className="size-3.5 text-brand" /> New chat in {project.name}</span>}
                  <span aria-hidden="true" className="glow-a pointer-events-none absolute -start-16 -top-10 size-56 rounded-full bg-brand/20 blur-3xl" />
                  <span aria-hidden="true" className="glow-b pointer-events-none absolute -end-12 top-24 size-48 rounded-full bg-brand/15 blur-3xl" />
                  {about.data && (!about.data.has_provider || !about.data.charter_customized) && (
                    <Link className="anim-rise relative rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm outline-none hover:bg-warning/15 focus-visible:ring-2 focus-visible:ring-ring" href="/settings/about" style={{ "--d": "800ms" } as React.CSSProperties}>
                      <span className="font-medium">Finish setup</span>
                      <span className="block text-muted-foreground text-xs">{!about.data.has_provider ? "Add an AI provider with a key." : "Write who this agent serves in its charter."}</span>
                    </Link>
                  )}
                </div>
                <Starters onPick={(prompt) => { setDraft(prompt); input.current?.focus(); }} />
              </div>
            )}
            {session && (
              <MessageList
                crew={crew}
                handlers={handlers}
                hasMore={hasMore}
                liveRoute={liveRoute}
                messages={messages}
                onLoadEarlier={() => void loadEarlier(session.id).catch((error) => fail(error))}
                raw={raw}
                running={running}
                sessionId={session.id}
                turnMinHeight={view.h ? Math.max(view.h - gap - 16, 0) : undefined}
              />
            )}
          </div>
        </div>
        {session && !atBottom && (
          <Button aria-label="Jump to latest" className="absolute start-1/2 z-20 -translate-x-1/2 shadow-md" style={{ bottom: view.dock + 24 }} onClick={() => { const el = scroller.current; if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" }); }} size="sm" variant="outline">
            <ArrowDownIcon /> Latest
          </Button>
        )}
        {/* The chat fades into the dark behind the input, which floats at the bottom and is narrower than the chat. */}
        <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 bottom-0 z-10 bg-gradient-to-t from-card from-35% via-card/85 to-transparent" style={{ height: view.dock + 72 }} />
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex justify-center px-3 pb-4" ref={dock}>
          <div className="pointer-events-auto w-full max-w-3xl">
            {compacting && (
              <div aria-live="polite" className="anim-rise mx-auto mb-2 flex w-fit items-center gap-2 rounded-full border bg-popover/90 px-3 py-1.5 text-xs shadow-sm" role="status">
                <RefreshCwIcon className="size-3.5 text-brand motion-safe:animate-spin" />
                <span>Compacting older turns…</span>
                <span className="text-muted-foreground">one small model call</span>
              </div>
            )}
            <BudgetStrip
              meter={stepMeter(turnSteps(messages, session?.bookkeeping), session?.max_steps ?? 0)}
              onContinue={() => void send("Continue from your handoff.")}
              running={running}
              sending={sending}
              stopped={endedOnBudget(messages)}
            />
            <Composer
              autonomy={shownAutonomy}
              commands={commands.data ?? []}
              crew={liveCrew.filter((m) => m.status === "running").map((m) => ({ name: m.agent, emoji: m.emoji, role: m.role }))}
              crewSize={shownCrewSize}
              reasoning={shownReasoning}
              modelInfo={modelInfo.data}
              context={sessionId ? activity?.context : null}
              sessionId={sessionId ?? undefined}
              inputRef={input}
              onAttach={(files) => void attach(files)}
              onAutonomy={(next) => (session ? void change({ autonomy: next }) : setAutonomy(next))}
              onCrewSize={(next) => (session ? void change({ crew_size: next }) : setCrewSize(next))}
              onReasoning={(next) => (session ? void change({ reasoning: next }) : setReasoning(next))}
              onChange={setDraft}
              modelPickerOpen={modelPickerOpen}
              onModelPickerOpenChange={setModelPickerOpen}
              onProvider={(next) => (session ? void change({ provider_id: next.providerId, model: next.model }) : setChoice(next))}
              onSend={(lane) => void send(draft, lane)}
              onStop={() => void post("/stop")}
              placeholder={session ? (session.status === "waiting" ? "Reply to the agent…" : "Ask anything, or type / for commands…") : ghost || "Ask anything, or type / for commands…"}
              answering={answering}
              provider={shown}
              running={running}
              sending={sending}
              value={draft}
            />
          </div>
        </div>
      </div>

      {activeMode && (
        <ModesDialog
          activeId={activeMode.id}
          key={modesOpen ? activeMode.id : "closed"}
          modes={modes}
          onChanged={onModesChanged}
          onOpenChange={setModesOpen}
          onUse={(id) => applyMode(id)}
          open={modesOpen}
        />
      )}

      <ConfirmDialog
        confirmLabel="Delete chat"
        description="The conversation and any agents it started are removed for good. The browser and your sign-ins are not affected."
        destructive
        onConfirm={async () => {
          await api(`/agent/sessions/${sessionId}`, { method: "DELETE" });
          onDeleted();
        }}
        onOpenChange={setDeleting}
        open={deleting}
        title="Delete chat"
      />
    </section>
  );
}
