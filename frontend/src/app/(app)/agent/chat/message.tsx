"use client";

// One item in the conversation. Memoised: a finished message renders once and stays put while the agent keeps
// streaming; only the reply being written subscribes to the streamed words (useStreamText).

import { ClipboardIcon, NotebookPenIcon, PencilIcon, RotateCcwIcon, XIcon, ZapIcon } from "lucide-react";
import { memo, useState } from "react";
import { useStreamText } from "@/components/agent-events";
import { FileCards } from "@/components/file-cards";
import { copyText } from "@/components/rich/copy-button";
import { RichText } from "@/components/rich/rich-text";
import { notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import type { AgentMessage, Lane } from "@/lib/agent";
import { ERROR_KIND } from "@/lib/providers";
import { hasRichBlocks } from "@/lib/rich-markdown";
import { cn } from "@/lib/utils";
import { DiffView } from "./steps";

/** Stable callbacks shared by every message in a chat (see Chat: they never change identity). */
export type MessageHandlers = {
  decide: (message: AgentMessage, approve: boolean) => Promise<void>;
  mail: (message: AgentMessage, change: { lane?: Lane; withdraw?: boolean }) => Promise<void>;
  edit: (text: string) => void;
  retry: () => void;
  save: (text: string) => void;
  toggleRaw: (id: number) => void;
  clearTaint: () => void;
};

type Props = { message: AgentMessage; raw: boolean; idle: boolean; isLastAssistant: boolean; isLastUser: boolean; handlers: MessageHandlers };

/** Run an action once: its buttons stay disabled until the server has answered, so a double click is one decision. */
function useBusy() {
  const [busy, setBusy] = useState(false);
  const run = (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    void action().finally(() => setBusy(false));
  };
  return [busy, run] as const;
}

function UserMessage({ message, idle, isLastUser, handlers }: Props) {
  const [busy, run] = useBusy();
  if (message.data.auto) return <p className="text-muted-foreground text-xs">{message.data.display}</p>;
  const text = message.data.display ?? message.content;
  if (message.data.state === "withdrawn") return null;
  if (message.data.state === "routed") {
    return (
      <div className="ms-8 flex flex-col items-end gap-1 self-end">
        <div className="whitespace-pre-wrap rounded-2xl rounded-ee-sm bg-muted px-3 py-2 text-sm">{text}</div>
        <span className="text-muted-foreground text-xs">Went to {message.data.to} · read at their next step</span>
      </div>
    );
  }
  if (message.data.state === "pending") {
    const lane = message.data.lane ?? "steer";
    return (
      <div className="ms-8 flex flex-col items-end gap-1 self-end">
        <div className="flex items-center gap-2">
          <div className="whitespace-pre-wrap rounded-2xl rounded-ee-sm border border-dashed bg-muted/40 px-3 py-2 text-sm">{text}</div>
          <ChannelChip via={message.data.via} />
        </div>
        <div className="flex items-center gap-1 text-muted-foreground text-xs">
          <span className="relative flex size-1.5"><span aria-hidden="true" className="absolute inline-flex size-full rounded-full bg-info motion-safe:animate-ping" /><span className="relative inline-flex size-1.5 rounded-full bg-info" /></span>
          {lane === "queue" ? "Waiting for her to finish" : lane === "redirect" ? "Cutting in…" : "Reaches her at the next step"}
          {lane !== "redirect" && <Button disabled={busy} onClick={() => run(() => handlers.mail(message, { lane: "redirect" }))} size="xs" variant="ghost"><ZapIcon /> Now</Button>}
          {lane === "queue" && <Button disabled={busy} onClick={() => run(() => handlers.mail(message, { lane: "steer" }))} size="xs" variant="ghost">Next step</Button>}
          <Button disabled={busy} onClick={() => run(() => handlers.mail(message, { withdraw: true }))} size="xs" variant="ghost"><XIcon /> Take back</Button>
        </div>
      </div>
    );
  }
  return (
    <div className="group ms-8 flex flex-col items-end gap-1 self-end">
      <div className="flex items-center gap-2">
        <div className="whitespace-pre-wrap rounded-2xl rounded-ee-sm bg-muted px-3 py-2 text-sm">{text}</div>
        {message.data.quick && <span className="rounded-full bg-brand/10 px-1.5 py-px font-medium text-[10px] text-brand">Quick</span>}
        <ChannelChip via={message.data.via} />
      </div>
      {message.data.frame && <span className="text-muted-foreground text-xs">{message.data.frame === "redirect" ? "She dropped her step to read this" : `Read at her next step${message.data.during ? ` · she was running ${message.data.during}` : ""}`}</span>}
      {isLastUser && idle && (
        <Button aria-label="Edit and resend" className="opacity-0 focus-visible:opacity-100 group-hover:opacity-100" onClick={() => handlers.edit(text)} size="xs" variant="ghost"><PencilIcon /> Edit</Button>
      )}
    </div>
  );
}

function Via({ message }: { message: AgentMessage }) {
  const via = message.data.via;
  if (!via) return null;
  return (
    <p className="text-muted-foreground text-xs">
      {via.provider} · <span className="font-mono">{via.model}</span>
      {via.trains && <span className="text-warning-foreground" title={via.trains_note}> · ⚠ may train on this chat</span>}
      {(via.fell_back?.length ?? 0) > 0 && <span> · after {via.fell_back?.map((f) => `${f.provider} (${ERROR_KIND[f.kind] ?? "failed"})`).join(", ")}</span>}
    </p>
  );
}

/** A tiny "WhatsApp" tag on a message that arrived over a channel, so its origin is visible next to the bubble. */
function ChannelChip({ via }: { via: AgentMessage["data"]["via"] }) {
  if (via?.channel !== "whatsapp") return null;
  return <span className="shrink-0 rounded-full bg-brand/10 px-1.5 py-px font-medium text-[10px] text-brand" title={via.from ? `From ${via.from} via WhatsApp` : "Via WhatsApp"}>WhatsApp</span>;
}

/** The reply being written: the only thing that re-renders for each streamed word. */
function StreamingAnswer({ message }: { message: AgentMessage }) {
  const streamed = useStreamText(message.id, true);
  const text = message.content + streamed;
  return (
    <div aria-busy="true" className="group flex min-w-0 flex-col gap-1">
      {text && <RichText source={text} streaming />}
      <span aria-hidden="true" className="h-4 w-1.5 rounded-sm bg-brand motion-safe:animate-pulse" />
      <Via message={message} />
    </div>
  );
}

function AssistantMessage({ message, raw, idle, isLastAssistant, handlers }: Props) {
  if (message.data.streaming) return <StreamingAnswer message={message} />;
  if (!message.content) return null;
  const rich = hasRichBlocks(message.content);
  return (
    <div className="group flex min-w-0 flex-col gap-1">
      {raw ? <pre className="overflow-x-auto whitespace-pre-wrap rounded-lg bg-muted/50 p-3 font-mono text-xs">{message.content}</pre> : <RichText source={message.content} />}
      <FileCards className="mt-1" text={message.content} />
      <Via message={message} />
      <div className="-ms-2 flex flex-wrap gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
        <Button onClick={async () => { if (await copyText(message.content)) notify("Copied"); }} size="xs" variant="ghost"><ClipboardIcon /> Copy</Button>
        {rich && <Button aria-pressed={raw} onClick={() => handlers.toggleRaw(message.id)} size="xs" variant="ghost">{raw ? "Show formatted" : "Show markdown"}</Button>}
        <Button onClick={() => handlers.save(message.content)} size="xs" variant="ghost"><NotebookPenIcon /> Save as note</Button>
        {isLastAssistant && idle && <Button onClick={handlers.retry} size="xs" variant="ghost"><RotateCcwIcon /> Retry</Button>}
      </div>
    </div>
  );
}

function Approval({ message, handlers }: Props) {
  const [busy, run] = useBusy();
  return (
    <div className={cn("flex flex-col gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm", message.data.state === "pending" && "anim-attention")}>
      <span className="font-medium">Allow this action?</span>
      <span className="break-words">{message.content.split("\n")[0]}</span>
      {message.content.includes("\n") && <DiffView text={message.content.split("\n").slice(1).join("\n")} />}
      {message.data.state === "pending" ? (
        <div className="flex gap-2">
          <Button disabled={busy} onClick={() => run(() => handlers.decide(message, true))} size="sm">Allow</Button>
          <Button disabled={busy} onClick={() => run(() => handlers.decide(message, false))} size="sm" variant="outline">Decline</Button>
        </div>
      ) : (
        <span className="text-muted-foreground text-xs">{message.data.state === "approved" ? "You allowed this." : "You declined this."}</span>
      )}
    </div>
  );
}

function MessageView(props: Props) {
  const { message, handlers } = props;
  switch (message.kind) {
    case "user":
      return <UserMessage {...props} />;
    case "assistant":
      return <AssistantMessage {...props} />;
    case "approval":
      return <Approval {...props} />;
    case "error":
      return <p className="rounded-lg bg-destructive/10 p-3 text-destructive-foreground text-sm">{message.content}</p>;
    case "notice":
      return (
        <div className="flex flex-col gap-1.5 rounded-lg bg-muted/60 p-3 text-muted-foreground text-xs">
          <span className="whitespace-pre-wrap">{message.content}</span>
          {(message.data.injection?.length ?? 0) > 0 && (
            <div>
              <Button onClick={handlers.clearTaint} size="xs" variant="ghost">
                Mark as false alarm
              </Button>
              <span className="ms-1"> clears the approval gate for this chat; the warning stays in the log</span>
            </div>
          )}
        </div>
      );
    default:
      return <p className="whitespace-pre-wrap text-muted-foreground text-xs">{message.content}</p>;
  }
}

export const Message = memo(MessageView);
