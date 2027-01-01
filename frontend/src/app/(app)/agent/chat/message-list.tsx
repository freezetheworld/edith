"use client";

// The conversation itself: folded tool steps, messages, and the live turn at the bottom (crew card, hidden thinking and the
// "Working" line). Finished items off-screen skip layout and paint (content-visibility), so a long chat stays cheap.

import { BrainIcon } from "lucide-react";
import { useMemo } from "react";
import { useThinking, useWeb } from "@/components/agent-events";
import { toWebSource } from "@/components/sources-context";
import { Button } from "@/components/ui/button";
import { WebSearch } from "@/components/ui/web-search";
import { useNow } from "@/hooks/use-now";
import type { AgentMessage, CrewMember, LiveRoute } from "@/lib/agent";
import { ERROR_KIND } from "@/lib/providers";
import { CrewCard } from "../crew/crew-card";
import { Message, type MessageHandlers } from "./message";
import { Steps } from "./steps";

type Item = { kind: "steps"; rows: AgentMessage[] } | { kind: "message"; message: AgentMessage };

/** Consecutive tool calls fold into one "steps" line; everything else is its own item. */
export function group(messages: readonly AgentMessage[]): Item[] {
  const items: Item[] = [];
  for (const message of messages) {
    if (message.kind === "assistant" && !message.content && !message.data.streaming) continue; // a tool-call-only turn shows nothing, so it must not split a run of steps
    const last = items.at(-1);
    if (message.kind === "tool") {
      if (last?.kind === "steps") last.rows.push(message);
      else items.push({ kind: "steps", rows: [message] });
    } else items.push({ kind: "message", message });
  }
  return items;
}

/** The model's hidden reasoning while it streams. Its own subscriber, so thinking chunks re-render only this box. */
function ThinkingBox({ sessionId, running }: { sessionId: number; running: boolean }) {
  const thinking = useThinking(sessionId);
  const now = useNow(running && !!thinking);
  if (!running || !thinking) return null;
  const seconds = Math.max(0, Math.round((now - thinking.since) / 1000));
  return (
    <div className="anim-rise flex flex-col gap-1.5 rounded-xl border border-dashed bg-muted/20 px-3 py-2">
      <p className="flex flex-wrap items-center gap-x-2 text-muted-foreground text-xs">
        <BrainIcon className="size-3.5 shrink-0 text-brand motion-safe:animate-pulse" />
        <span className="font-medium">Thinking</span>
        <span className="tabular-nums">{seconds}s</span>
        <span className="text-[0.7rem] opacity-70">hidden reasoning, shown as it arrives</span>
      </p>
      {/* Newest thoughts at the bottom: the box clips the top rather than the end of a long train of thought. */}
      <div className="flex max-h-24 flex-col justify-end overflow-hidden">
        <p className="whitespace-pre-wrap break-words text-muted-foreground text-xs">{thinking.text}</p>
      </div>
    </div>
  );
}

function WorkingLine({ sessionId, liveRoute }: { sessionId: number; liveRoute?: LiveRoute }) {
  const web = useWeb(sessionId);
  const found = useMemo(() => Object.values(web?.sources ?? {}).sort((a, b) => a.n - b.n).map(toWebSource), [web?.sources]);
  return (
    <div className="flex flex-col gap-1.5">
    {web?.active && <WebSearch className="w-auto max-w-[560px]" label={web.label.startsWith("Reading ") ? web.label : undefined} query={web.label.startsWith("Searching: ") ? web.label.slice(11) : undefined} sources={found} status="searching" />}
    <p className="flex flex-wrap items-center gap-x-2 text-sm">
      <span className="shimmer-text">Working</span>
      <span className="dots text-muted-foreground" aria-hidden="true"><span>.</span><span>.</span><span>.</span></span>
      {liveRoute?.phase === "fallback" && liveRoute.failed ? (
        <span className="text-warning-foreground text-xs">{liveRoute.failed.provider}: {ERROR_KIND[liveRoute.failed.kind] ?? "failed"}. Trying the next one…</span>
      ) : liveRoute?.provider ? (
        <span className="text-muted-foreground text-xs">
          {liveRoute.fell_back.length > 0 && <>after {liveRoute.fell_back.map((f) => f.provider).join(", ")} · </>}
          using <span className="font-medium text-foreground">{liveRoute.provider}</span> · <span className="font-mono">{liveRoute.model}</span>
          {liveRoute.trains && <span className="text-warning-foreground" title={liveRoute.trains_note}> · ⚠ may train on this chat</span>}
        </span>
      ) : null}
    </p>
    </div>
  );
}

type Props = {
  sessionId: number;
  messages: readonly AgentMessage[];
  crew: CrewMember[];
  running: boolean;
  raw: ReadonlySet<number>;
  handlers: MessageHandlers;
  liveRoute?: LiveRoute;
  hasMore: boolean;
  onLoadEarlier: () => void;
  /** The visible height minus the input, so the live turn fills a screen and sending scrolls it to the top. */
  turnMinHeight?: number;
};

/** Which delegate step each crew member belongs to: the first that finished after it started. None yet = still live. */
export function useCrewSteps(messages: readonly AgentMessage[]) {
  const delegateSteps = useMemo(
    () => messages.filter((m) => m.kind === "tool" && m.data.name === "delegate").map((m) => ({ id: m.id, end: new Date(m.created_at).getTime() })).sort((a, b) => a.end - b.end),
    [messages],
  );
  return (m: CrewMember) => delegateSteps.find((d) => d.end >= new Date(m.started).getTime() - 1500)?.id;
}

export function MessageList({ sessionId, messages, crew, running, raw, handlers, liveRoute, hasMore, onLoadEarlier, turnMinHeight }: Props) {
  const items = useMemo(() => group(messages), [messages]);
  const stepOf = useCrewSteps(messages);
  const liveCrew = crew.filter((m) => stepOf(m) === undefined);
  const lastAssistantId = useMemo(() => [...messages].reverse().find((m) => m.kind === "assistant" && m.content)?.id, [messages]);
  const lastUserId = useMemo(() => [...messages].reverse().find((m) => m.kind === "user" && !m.data.auto)?.id, [messages]);
  const lastGroupIndex = items.findLastIndex((i) => i.kind === "steps");
  const turnStart = items.findLastIndex((i) => i.kind === "message" && i.message.kind === "user" && !i.message.data.auto);
  const last = messages.at(-1);
  const idle = !running;

  const renderItem = (item: Item, index: number, settled: boolean) => {
    // Finished turns above the live one skip layout and paint while off-screen.
    const className = settled ? "anim-rise [contain-intrinsic-size:auto_120px] [content-visibility:auto]" : "anim-rise";
    const style = { "--d": `${Math.min(index, 8) * 30}ms` } as React.CSSProperties;
    if (item.kind === "steps") {
      return (
        <div className={className} key={item.rows[0]!.id} style={style}>
          <Steps live={running && index === lastGroupIndex} rows={item.rows} sessionId={sessionId} />
          {item.rows
            .filter((r) => r.data.name === "delegate")
            .map((r) => {
              const batch = crew.filter((m) => stepOf(m) === r.id);
              return batch.length ? (
                <div className="mt-2" key={`crew-${r.id}`}>
                  <CrewCard members={batch} />
                </div>
              ) : null;
            })}
        </div>
      );
    }
    const m = item.message;
    return (
      <div className={className} key={m.id} style={style}>
        <Message handlers={handlers} idle={idle} isLastAssistant={m.id === lastAssistantId} isLastUser={m.id === lastUserId} message={m} raw={raw.has(m.id)} />
      </div>
    );
  };

  return (
    <>
      {hasMore && (
        <Button className="self-center" onClick={onLoadEarlier} size="xs" variant="ghost">Load earlier messages</Button>
      )}
      {items.slice(0, turnStart < 0 ? items.length : turnStart).map((item, index) => renderItem(item, index, true))}
      {turnStart >= 0 && (
        // The last message you sent, the answer under it and the "working" line are one block that is at least a screen tall.
        // Sending scrolls it to the top: your message, the AI typing beneath it, then empty space, then the input.
        <div className="flex flex-col gap-3" style={{ minHeight: turnMinHeight }}>
          {items.slice(turnStart).map((item, index) => renderItem(item, turnStart + index, false))}
          {liveCrew.length > 0 && (running || liveCrew.some((m) => m.status !== "idle")) && <CrewCard members={liveCrew} />}
          <ThinkingBox running={running} sessionId={sessionId} />
          {running && !last?.data.streaming && <WorkingLine liveRoute={liveRoute} sessionId={sessionId} />}
        </div>
      )}
    </>
  );
}
