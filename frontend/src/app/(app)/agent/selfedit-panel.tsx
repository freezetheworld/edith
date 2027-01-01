"use client";

import { useState, useCallback } from "react";
import { useTouched } from "@/components/agent-events";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { DiffView } from "@/app/(app)/agent/chat/steps";
import { Button } from "@/components/ui/button";

type Proposal = {
  id: string;
  path: string;
  summary: string;
  diff: string;
  status: string;
};

function ProposalRow({ p, sessionId, onDone }: { p: Proposal; sessionId: number; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const act = useCallback(
    async (action: "apply" | "reject") => {
      setBusy(true);
      setMsg(null);
      try {
        const r = await api<{ ok: boolean; text: string }>(`/selfedit/${p.id}/${action}`, { method: "POST", body: { session_id: sessionId } });
        if (!r.ok) throw new Error(r.text);
        setMsg(action === "apply" ? "Applied." : "Rejected.");
        onDone();
      } catch (e) {
        setMsg(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    },
    [p.id, sessionId, onDone],
  );

  return (
    <li className="rounded-lg border bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-xs font-medium text-card-foreground">{p.summary}</p>
          <p className="truncate text-[0.65rem] text-muted-foreground">{p.path}</p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button size="sm" variant="default" disabled={busy} onClick={() => act("apply")}>
            Apply
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => act("reject")}>
            Reject
          </Button>
        </div>
      </div>
      <div className="mt-2">
        <DiffView text={p.diff} />
      </div>
      {msg && <p className={cn("mt-2 text-[0.7rem]", msg === "Applied." ? "text-success-foreground" : "text-destructive-foreground")}>{msg}</p>}
    </li>
  );
}

export function SelfEditPanel({ sessionId }: { sessionId: number }) {
  // A proposal is a step in the chat (self_edit_propose): reload when the chat changes, not on a timer.
  const touched = useTouched(sessionId);
  const api_ = useApi<Proposal[]>(`/selfedit/proposals?session_id=${sessionId}`, { live: touched }); // api() unwraps {data}
  const proposals = api_.data ?? [];
  const error = api_.error;
  const reload = api_.reload;

  return (
    <div className="flex flex-col gap-2 p-3">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">Self-edit proposals</h2>
        <Button size="sm" variant="ghost" onClick={() => void reload()}>
          Refresh
        </Button>
      </div>
      {error && <p className="rounded-md bg-destructive/10 px-2 py-1 text-xs text-destructive-foreground">{error}</p>}
      {proposals.length === 0 && !error && (
        <p className="text-xs text-muted-foreground">No pending proposals. Ask me to change my own code and it will show up here for review.</p>
      )}
      <ul className="flex flex-col gap-2">
        {proposals.map((p) => (
          <ProposalRow key={p.id} p={p} sessionId={sessionId} onDone={() => void reload()} />
        ))}
      </ul>
    </div>
  );
}
