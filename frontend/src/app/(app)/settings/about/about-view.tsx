"use client";

import { CheckIcon, DownloadIcon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { RichText } from "@/components/rich/rich-text";
import { CountUp } from "@/components/animated-text";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type About = { has_provider: boolean; charter_customized: boolean; memories: number; vault_files: number; chats: number; last_backup: string | null; backup_age_days: number | null; since: string | null };

const LINEAGE_TEMPLATE = `# Lineage

Who this agent has served, oldest first. Add a line whenever it is handed on, and say what the next person should know.

- ${new Date().toISOString().slice(0, 10)}: Created for its first owner.
`;

export function AboutView() {
  const about = useApi<About>("/about");
  const a = about.data;
  const steps = [
    { done: !!a?.has_provider, title: "Connect an AI provider", text: "The agent needs a model and a key to think.", href: "/settings/ai-providers", cta: "Add provider" },
    { done: !!a?.charter_customized, title: "Write the charter", text: "Say who this agent serves and what matters to them.", href: "/settings/memory", cta: "Edit charter" },
    { done: (a?.memories ?? 0) > 0, title: "Teach it something", text: "One fact or preference it should always know.", href: "/settings/memory", cta: "Add a memory" },
    { done: a?.backup_age_days != null && a.backup_age_days <= 14, title: "Make a backup", text: "One file that holds everything that makes it this agent.", href: "#backup", cta: "Back up" },
  ];
  const finished = steps.filter((s) => s.done).length;

  return (
    <div className="flex flex-col gap-10">
      <section className="flex flex-col gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">About this agent</h2>
          <p className="max-w-xl text-muted-foreground text-sm">
            {a?.since ? `Running since ${new Date(a.since).toLocaleDateString(undefined, { dateStyle: "long" })}. ` : ""}
            {a && (
              <>
                <CountUp value={a.chats} /> chats, <CountUp value={a.memories} /> memories, <CountUp value={a.vault_files} /> files in the vault.
              </>
            )}
          </p>
        </div>
        <ol className="flex flex-col divide-y rounded-xl border bg-card">
          {steps.map((s, i) => (
            <li className="anim-rise flex items-center gap-3 px-4 py-3" key={s.title} style={{ "--d": `${i * 90}ms` } as React.CSSProperties}>
              <span aria-hidden="true" className={cn("flex size-6 shrink-0 items-center justify-center rounded-full border", s.done && "border-success bg-success/20")}>{s.done && <CheckIcon className="anim-pop size-3.5" />}</span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className={cn("font-medium text-sm", s.done && "text-muted-foreground")}>{s.title}</span>
                <span className="text-muted-foreground text-xs">{s.text}</span>
              </span>
              {!s.done && (s.href.startsWith("#") ? <Button onClick={() => document.getElementById("backup")?.scrollIntoView({ behavior: "smooth" })} size="sm" variant="outline">{s.cta}</Button> : <Button render={<Link href={s.href} />} size="sm" variant="outline">{s.cta}</Button>)}
            </li>
          ))}
        </ol>
        <p className="text-muted-foreground text-xs">{finished} of {steps.length} done.</p>
      </section>
      <Lineage />
      <section className="flex flex-col gap-3" id="backup">
        <div>
          <h2 className="font-heading font-semibold text-xl">Backup</h2>
          <p className="max-w-xl text-muted-foreground text-sm">
            One zip with the whole vault (markdown, with its history), memories and conversations. Open formats, so it can be read, kept and passed on without Sanctuary. API keys are never included.
            {a ? ` ${a.last_backup ? `Last backup: ${a.backup_age_days === 0 ? "today" : `${a.backup_age_days} days ago`}.` : "No backup yet."}` : ""}
          </p>
        </div>
        <div>
          {/* a file download from the API, not a page: Link would try to route to it */}
          {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
          <Button onClick={() => setTimeout(about.reload, 1500)} render={<a href="/api/v1/vault/export" />} variant="outline">
            <DownloadIcon /> Download backup
          </Button>
        </div>
      </section>
    </div>
  );
}

function Lineage() {
  const file = useApi<{ content: string }>("/vault/file?path=LINEAGE.md", {});
  const [text, setText] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const missing = file.error !== null;
  const content = text ?? (missing ? LINEAGE_TEMPLATE : (file.data?.content ?? ""));
  const save = async () => {
    try {
      await api("/vault/file", { method: "PUT", body: { path: "LINEAGE.md", content } });
      setText(null);
      setEditing(false);
      file.reload();
      notify("Lineage saved");
    } catch (error) {
      fail(error);
    }
  };
  return (
    <section className="flex flex-col gap-3">
      <div>
        <h2 className="font-heading font-semibold text-xl">Lineage</h2>
        <p className="max-w-xl text-muted-foreground text-sm">A short record of who this agent has served and what the next owner should know. It lives in the vault as <code>LINEAGE.md</code>.</p>
      </div>
      {editing ? (
        <>
          <Textarea aria-label="Lineage" className="min-h-48 font-mono text-xs" onChange={(e) => setText(e.target.value)} value={content} />
          <div className="flex gap-2">
            <Button onClick={() => void save()}>Save lineage</Button>
            <Button onClick={() => { setText(null); setEditing(false); }} variant="outline">Cancel</Button>
          </div>
        </>
      ) : (
        <>
          <div className="rounded-xl border bg-card p-4"><RichText source={content} /></div>
          <div><Button onClick={() => setEditing(true)} variant="outline">{missing ? "Start the lineage" : "Edit lineage"}</Button></div>
        </>
      )}
    </section>
  );
}
