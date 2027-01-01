"use client";

// Self-edit: the code changes EDITH proposed to herself in one chat, and the capability packs the growth loop drafted from
// lessons that keep recurring. Both wait for the owner. The chat is ?chat=<id>, else the one open on the agent page.

import { useCallback, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useActiveChatId, useSessions } from "@/components/agent-events";
import { Button } from "@/components/ui/button";
import { SelfEditPanel } from "@/app/(app)/agent/selfedit-panel";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type Draft = { lesson_id: number; slug: string; recurred: number; why: string; pack_md: string; draft: { slug: string; summary: string } };

function DraftRow({ d, onDone }: { d: Draft; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [open, setOpen] = useState(false);
  const approve = useCallback(async () => {
    setBusy(true);
    try {
      const r = await api<{ pack: string }>(`/grown/${d.lesson_id}/approve`, { method: "POST" });
      setMsg({ ok: true, text: `Saved as pack ${r.pack}.` });
      onDone();
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }, [d.lesson_id, onDone]);
  return (
    <li className="rounded-lg border bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-medium text-card-foreground text-xs">{d.draft.slug}: {d.draft.summary}</p>
          <p className="truncate text-[0.65rem] text-muted-foreground">Lesson #{d.lesson_id} came back {d.recurred}×{d.why ? `: ${d.why}` : ""}</p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button onClick={() => setOpen((o) => !o)} size="sm" variant="ghost">{open ? "Hide" : "Preview"}</Button>
          <Button disabled={busy} onClick={() => void approve()} size="sm">Approve</Button>
        </div>
      </div>
      {open && <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-muted p-2 text-[0.7rem]">{d.pack_md}</pre>}
      {msg && <p className={cn("mt-2 text-[0.7rem]", msg.ok ? "text-success-foreground" : "text-destructive-foreground")}>{msg.text}</p>}
    </li>
  );
}

function GrownDrafts() {
  const drafts = useApi<Draft[]>("/grown/proposals");
  const list = drafts.data ?? [];
  return (
    <div className="flex flex-col gap-2 p-3">
      <h2 className="font-semibold text-sm">Growth drafts</h2>
      {drafts.error && <p className="text-muted-foreground text-xs">Growth drafts are unavailable ({drafts.error}). The Growth drafts plugin may be switched off.</p>}
      {!drafts.error && list.length === 0 && <p className="text-muted-foreground text-xs">No drafts. A lesson that keeps coming back becomes a pack draft here.</p>}
      <ul className="flex flex-col gap-2">
        {list.map((d) => (
          <DraftRow d={d} key={d.lesson_id} onDone={() => void drafts.reload()} />
        ))}
      </ul>
    </div>
  );
}

export function SelfEditPage() {
  const sessions = useSessions();
  const activeChat = useActiveChatId();
  const asked = Number(useSearchParams().get("chat")) || null;
  const sessionId = asked ?? activeChat ?? sessions.find((s) => !s.parent_id)?.id ?? null;
  const title = sessions.find((s) => s.id === sessionId)?.title;
  return (
    <div className="mx-auto flex max-w-3xl flex-col">
      {sessionId ? (
        <>
          {title && <p className="px-3 pt-3 text-muted-foreground text-xs">Proposals from: {title}</p>}
          <SelfEditPanel sessionId={sessionId} />
        </>
      ) : (
        <p className="p-4 text-muted-foreground text-sm">No chat yet. Start a conversation, then open Self-edit.</p>
      )}
      <GrownDrafts />
    </div>
  );
}
