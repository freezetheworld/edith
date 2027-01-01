"use client";

// The mission's lead chat as a dock panel (docs/31 §15.4): Claude Code's turns in the hidden lead chat, the run that is
// live right now, and a composer that talks to the lead through POST /orchestra/missions/{id}/say. The transcript rows
// are the /agent Claude panel's own (imported, not copied); the live run comes from the claude slice of the one SSE
// connection, never a new EventSource. The owner is never blocked: while Claude works, a message is queued as a note
// that reaches Claude at its next sanctuary tool call (shown here as waiting, then read).

import { SquareIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { useClaude, useMissionLive } from "@/components/agent-events";
import { ClaudeCodeWordmark, ClaudeSpark } from "@/components/icons/claude";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { ApiRequestError } from "@/lib/api";
import { type ClaudeStatus, type LeadNote, sayLead, stopClaude } from "@/lib/claude";
import { Elapsed, Prompt, Rows, TurnView } from "../../agent/panels/claude-panel";

function LeadComposer({ missionId, busy, onSent }: { missionId: number; busy: boolean; onSent: (note: LeadNote | undefined) => void }) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  // A refusal (no Claude node yet, an empty message) is shown where the owner is typing, not as a toast.
  const [refused, setRefused] = useState<string | null>(null);

  const send = async () => {
    const prompt = text.trim();
    if (!prompt || sending) return;
    setSending(true);
    setRefused(null);
    try {
      const out = await sayLead(missionId, prompt);
      setText("");
      onSent(out.note);
    } catch (error) {
      if (error instanceof ApiRequestError && (error.status === 409 || error.status === 422)) setRefused(error.message);
      else fail(error, "Could not message the lead");
    } finally {
      setSending(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-1 border-t p-2"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      {refused && (
        <p className="px-0.5 text-[0.66rem] text-warning-foreground" role="status">
          {refused}
        </p>
      )}
      <div className="flex items-end gap-1.5">
        <textarea
          aria-label="Message the mission's lead"
          className="max-h-28 min-h-9 w-full resize-none rounded-md border bg-background px-2 py-1.5 text-xs outline-none placeholder:text-muted-foreground/70 focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
          disabled={sending}
          onChange={(event) => {
            setText(event.target.value);
            if (refused) setRefused(null);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void send();
            }
          }}
          placeholder={busy ? "Claude is working — your message reaches it at its next step" : "Tell the lead what to do…"}
          rows={1}
          value={text}
        />
        <Button disabled={sending || !text.trim()} size="sm" type="submit">
          Send
        </Button>
      </div>
    </form>
  );
}

export function LeadPanel({ missionId }: { missionId: number }) {
  // The mission and the owner's notes come live from the mission's frames; only the lead chat's turns are fetched.
  const mission = useMissionLive(missionId);
  const detail = mission?.detail?.id === missionId ? mission.detail : null;
  const lead = detail ? detail.lead.session_id : null;
  const view = useApi<ClaudeStatus>(lead ? `/agent/sessions/${lead}/claude` : null);
  const status = lead && view.data ? view.data : null;
  const live = useClaude(status?.root ?? lead);
  const busy = live ? live.phase !== "end" : Boolean(status?.running);
  const reload = view.reload;
  const [sent, setSent] = useState<LeadNote[]>([]); // shown at once, before the frame with the note arrives
  // Only the notes of the run on screen: queued ones, and ones read since this run started.
  const runStart = live?.at ?? (status?.running?.at ? status.running.at : 0);
  const known = mission?.notes ?? [];
  const merged = [...known, ...sent.filter((note) => !known.some((have) => have.id === note.id))];
  const notes = merged.filter((note) => !note.read_at || (busy && new Date(note.read_at).getTime() >= runStart));

  useEffect(() => {
    if (live?.phase === "end") reload();
  }, [live?.phase, live?.n, reload]);

  const error = view.error;
  if (error) return <p className="px-6 py-8 text-center text-destructive-foreground text-xs">{error}</p>;
  if (!lead) return <p className="px-6 py-8 text-center text-muted-foreground text-xs">Loading the lead…</p>;

  const turns = status?.turns ?? [];
  const model = live?.model || status?.model || status?.session?.model || "Claude Code";
  const since = status?.running?.at ?? live?.at;
  const livePrompt = live?.prompt || status?.running?.prompt || "";
  const liveBy = live?.by || status?.running?.by || "person";

  // The lead chat's own stop route (features/claude), the same one the /agent panel uses; nothing new is invented.
  const stop = async () => {
    try {
      await stopClaude(lead);
      await reload();
    } catch (error) {
      fail(error, "Could not stop Claude");
    }
  };

  return (
    <div className="claude-theme flex min-h-0 flex-1 flex-col bg-background text-foreground">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b px-3 py-2 text-xs">
        <ClaudeSpark className="size-4 shrink-0" />
        <span className="min-w-0 truncate font-medium">{model}</span>
        <span className="rounded-full border px-1.5 py-0.5 text-[0.62rem] text-muted-foreground">lead</span>
        <span className="text-muted-foreground tabular-nums">
          {turns.length} turn{turns.length === 1 ? "" : "s"}
        </span>
        <span className="text-muted-foreground tabular-nums">${(status?.total_cost_usd ?? 0).toFixed(2)}</span>
        {busy && (
          <Button className="ms-auto" onClick={() => void stop()} size="xs" variant="outline">
            <SquareIcon className="size-3" /> Stop
          </Button>
        )}
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {turns.length === 0 && !busy ? (
          <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
            <ClaudeCodeWordmark className="h-5 w-auto text-foreground" />
            <p className="text-muted-foreground text-xs">
              {detail?.origin === "terminal" ? "This mission is led from a Claude Code terminal; its turns are not stored here." : "The lead has not run yet. Tell it what to build."}
            </p>
          </div>
        ) : (
          <ol className="flex flex-col">
            {turns.map((turn) => (
              <TurnView key={turn.n} turn={turn} />
            ))}
          </ol>
        )}

        {busy && (
          <div className="flex flex-col gap-2 border-t bg-brand/5 px-3 py-3">
            {livePrompt && <Prompt by={liveBy} text={livePrompt} />}
            <div aria-live="polite" className="flex items-center gap-2 text-[0.68rem] text-muted-foreground">
              <span aria-hidden="true" className="size-1.5 rounded-full bg-brand motion-safe:animate-pulse" />
              Claude is working…
              {since !== undefined && <Elapsed since={since} />}
            </div>
            <Rows live rows={live?.rows ?? []} />
          </div>
        )}

        {notes.length > 0 && (
          <ul aria-label="Your messages to Claude" className="flex flex-col gap-1.5 border-t px-3 py-2">
            {notes.map((note) => (
              <li className="flex flex-col items-end gap-0.5" key={note.id}>
                <div className="max-w-[85%] whitespace-pre-wrap rounded-lg rounded-ee-sm border border-dashed bg-muted/40 px-2.5 py-1.5 text-xs">{note.text}</div>
                <span className="text-[0.6rem] text-muted-foreground">
                  {note.source === "api" && <span className="me-1 rounded border px-1 font-medium text-foreground/80" title="Sent by a script or tool through the API, not typed here. Claude is told it is not your message.">via API</span>}
                  {note.read_at
                    ? `Claude read it at ${new Date(note.read_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
                    : busy
                      ? "Waiting for Claude's next step…"
                      : "Starts Claude's next turn"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <LeadComposer
        busy={busy}
        missionId={missionId}
        onSent={(note) => {
          void reload();
          if (note) setSent((have) => [...have, note]);
        }}
      />
    </div>
  );
}
