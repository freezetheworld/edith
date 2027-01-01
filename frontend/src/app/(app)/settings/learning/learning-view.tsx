"use client";

import { PencilIcon, Trash2Icon } from "lucide-react";
import { useState } from "react";
import { EmptyState, Timestamp } from "@/components/kit";
import { fail, LoadError } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";

type Trigger = { on?: string; keywords?: string[]; tool?: string; signature_class?: string; domain?: string; arg_contains?: string };
type Lesson = {
  id: number;
  slug: string;
  kind: "rule" | "playbook";
  origin: "owner" | "review";
  state: "candidate" | "trial" | "active" | "retired" | "rejected";
  locked: boolean;
  trigger: Trigger;
  text: string;
  why: string;
  applied: number;
  withheld: number;
  recurred: number;
  recurred_withheld: number;
  owner_rejects: number;
  created_at: string;
  last_applied_at: string | null;
};
type Incident = {
  id: number;
  session_id: number;
  kind: string;
  failure_class: string;
  tool: string;
  signature: string;
  trust: string;
  text: string;
  reviewed_at: string | null;
  lesson_id: number | null;
  created_at: string;
};

const TONE: Record<Lesson["state"], string> = {
  active: "bg-info/15 text-info-foreground",
  trial: "bg-warning/15 text-warning-foreground",
  candidate: "bg-muted text-muted-foreground",
  retired: "bg-muted text-muted-foreground",
  rejected: "bg-destructive/10 text-destructive-foreground",
};

function triggerLabel(trigger: Trigger): string {
  if (!trigger?.on || trigger.on === "always") return "always";
  if (trigger.on === "input") return `when you say: ${(trigger.keywords ?? []).join(", ")}`;
  if (trigger.on === "tool") return `on ${trigger.tool}${trigger.arg_contains ? ` containing ${trigger.arg_contains}` : ""}`;
  return `after ${trigger.signature_class ?? "a failure"}${trigger.tool ? ` in ${trigger.tool}` : ""}${trigger.domain ? ` on ${trigger.domain}` : ""}`;
}

export function LearningView() {
  const lessons = useApi<Lesson[]>("/learning/lessons");
  const incidents = useApi<Incident[]>("/learning/incidents");
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);

  const act = async (lesson: Lesson, action: "keep" | "reject") => {
    try {
      await api(`/learning/lessons/${lesson.id}/${action}`, { method: "POST" });
      lessons.reload();
    } catch (error) {
      fail(error);
    }
  };
  const save = async () => {
    if (!editing?.text.trim()) return;
    try {
      await api(`/learning/lessons/${editing.id}`, { method: "PATCH", body: { text: editing.text } });
      setEditing(null);
      lessons.reload();
    } catch (error) {
      fail(error);
    }
  };
  const remove = async (lesson: Lesson) => {
    try {
      await api(`/learning/lessons/${lesson.id}`, { method: "DELETE" });
      lessons.reload();
    } catch (error) {
      fail(error);
    }
  };

  return (
    <div className="flex flex-col gap-10">
      <section className="flex flex-col gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">Lessons</h2>
          <p className="max-w-2xl text-muted-foreground text-sm">
            Small rules earned from repeated failures and your corrections. A lesson starts as a candidate, is tried on trial, and is
            retired if it does not help. It can advise but never change what the agent is allowed to do. Teach one directly with{" "}
            <code>/learn &lt;rule&gt;</code>; see the count with <code>/learning</code>.
          </p>
        </div>
        {lessons.error && <LoadError message={lessons.error} onRetry={lessons.reload} title="Lessons unavailable" />}
        {lessons.data?.length === 0 && (
          <EmptyState description="Teach one with /learn in chat, or wait for a repeated failure to be reviewed." title="Nothing learned yet" />
        )}
        <ul className="flex flex-col divide-y rounded-xl border bg-card empty:hidden">
          {(lessons.data ?? []).map((lesson, i) => (
            <li className="anim-rise flex items-start gap-3 px-4 py-3" key={lesson.id} style={{ "--d": `${Math.min(i, 10) * 35}ms` } as React.CSSProperties}>
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                {editing?.id === lesson.id ? (
                  <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
                    <Textarea aria-label="Edit lesson" autoFocus className="min-h-20 text-sm" onChange={(e) => setEditing({ id: lesson.id, text: e.target.value })} value={editing.text} />
                    <div className="flex gap-2">
                      <Button size="sm" type="submit">Save as mine</Button>
                      <Button onClick={() => setEditing(null)} size="sm" type="button" variant="ghost">Cancel</Button>
                    </div>
                  </form>
                ) : (
                  <span className="text-sm">{lesson.text}</span>
                )}
                <span className="text-muted-foreground text-xs">
                  <span className={`me-1.5 rounded px-1.5 py-0.5 ${TONE[lesson.state]}`}>{lesson.state}</span>
                  {lesson.kind} · {triggerLabel(lesson.trigger)} · {lesson.origin === "owner" ? "yours" : "from review"}
                  {lesson.locked ? " · locked" : ""} · used {lesson.applied}×, withheld {lesson.withheld}×, recurred {lesson.recurred}×
                  {lesson.last_applied_at ? <> · last <Timestamp iso={lesson.last_applied_at} /></> : null}
                </span>
                {lesson.why && <span className="text-muted-foreground text-xs">Why: {lesson.why}</span>}
              </div>
              {(lesson.state === "candidate" || lesson.state === "trial") && (
                <Button onClick={() => void act(lesson, "keep")} size="sm" variant="outline">Keep</Button>
              )}
              {lesson.state !== "rejected" && !lesson.locked && (
                <Button onClick={() => void act(lesson, "reject")} size="sm" variant="ghost">Reject</Button>
              )}
              <Button aria-label="Edit this lesson" onClick={() => setEditing({ id: lesson.id, text: lesson.text })} size="icon-sm" variant="ghost"><PencilIcon /></Button>
              <Button aria-label="Delete this lesson" onClick={() => void remove(lesson)} size="icon-sm" variant="ghost"><Trash2Icon /></Button>
            </li>
          ))}
        </ul>
      </section>

      <section className="flex flex-col gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">Incidents</h2>
          <p className="max-w-2xl text-muted-foreground text-sm">
            What the harness noticed: repeated failures, denials, corrections and stops. A single dead web page is counted but not reviewed.
            The reviewer sees harness facts and local excerpts, never page text.
          </p>
        </div>
        {incidents.error && <LoadError message={incidents.error} onRetry={incidents.reload} title="Incidents unavailable" />}
        {incidents.data?.length === 0 && <EmptyState description="No failures, denials or corrections recorded yet." title="Nothing to review" />}
        <ul className="flex flex-col divide-y rounded-xl border bg-card empty:hidden">
          {(incidents.data ?? []).map((incident) => (
            <li className="flex items-start gap-3 px-4 py-2.5" key={incident.id}>
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="text-sm">
                  {incident.kind}
                  {incident.failure_class ? ` · ${incident.failure_class}` : ""}
                  {incident.tool ? ` · ${incident.tool}` : ""}
                  {incident.signature ? ` · ${incident.signature}` : ""}
                </span>
                {incident.text && <span className="text-muted-foreground text-xs">{incident.text}</span>}
                <span className="text-muted-foreground text-xs">
                  {incident.trust} evidence · <Timestamp iso={incident.created_at} /> · {incident.reviewed_at ? "reviewed" : "waiting for review"}
                  {incident.lesson_id ? ` · lesson ${incident.lesson_id}` : ""}
                </span>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
