"use client";

// What waits on the owner in this mission (GET /missions/{id}/waiting): approvals in the lead and crew chats, a proposed
// plan, open questions and blockers, and acceptance criteria only the owner can tick. Read-only here (docs/31 rule 3):
// each row links to where the owner acts on it.

import type { Waiting } from "@/lib/orchestra";

/** The page reads GET /missions/{id}/waiting once (the rail's tab shows its count) and passes it here. */
export function WaitingPanel({ data, onTicket }: { data: Waiting | null; onTicket: (key: string) => void }) {
  if (!data) return <p className="px-3 py-2 text-[11px] text-muted-foreground">Loading…</p>;
  if (data.count === 0) return <p className="px-6 py-6 text-center text-muted-foreground text-xs">Nothing waits on you.</p>;

  const Key = ({ k }: { k: string }) =>
    k ? (
      <button className="font-mono hover:underline" onClick={() => onTicket(k)} type="button">
        {k}
      </button>
    ) : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3 text-[11px]">
      {data.approvals.length > 0 && (
        <section>
          <h3 className="mb-1 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Approvals</h3>
          <ul className="flex flex-col gap-1.5">
            {data.approvals.map((a) => (
              <li className="rounded-lg border px-2.5 py-1.5" key={a.message_id}>
                <span className="flex gap-2 text-muted-foreground">
                  <Key k={a.ticket_key} />
                  <span>{a.agent || "lead"}</span>
                  <a className="ms-auto text-brand hover:underline" href={`/agent#chat-${a.session_id}`}>open chat</a>
                </span>
                <p className="line-clamp-3">{a.what.split("\n")[0]}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.plan.length > 0 && (
        <section>
          <h3 className="mb-1 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Plan to approve</h3>
          <ul className="flex flex-col gap-1">
            {data.plan.map((p) => (
              <li className="flex gap-2" key={p.key}>
                <Key k={p.key} />
                <span className="truncate">{p.title}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.questions.length > 0 && (
        <section>
          <h3 className="mb-1 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Questions and blockers</h3>
          <ul className="flex flex-col gap-1.5">
            {data.questions.map((q, i) => (
              <li className="rounded-lg border px-2.5 py-1.5" key={`${q.ticket_key}-${i}`}>
                <span className="flex gap-2 text-muted-foreground">
                  <Key k={q.ticket_key} />
                  <span>{q.kind}</span>
                </span>
                <p>{q.text}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.owner_criteria.length > 0 && (
        <section>
          <h3 className="mb-1 text-[0.65rem] text-muted-foreground uppercase tracking-wide">Criteria only you can tick</h3>
          <ul className="flex flex-col gap-1">
            {data.owner_criteria.map((c) => (
              <li className="flex gap-2" key={`${c.ticket_key}-${c.criterion_id}`}>
                <Key k={c.ticket_key} />
                <span>{c.text}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
