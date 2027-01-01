"use client";

import { PlayIcon, RotateCcwIcon, SquareIcon } from "lucide-react";
import { useState } from "react";
import { StatusDot } from "@/components/kit";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";

type BrowserStatus = { running: boolean; mode: string; container: string; tabs: number; url: string; idle_for_s: number; idle_minutes: number };
type Tab = { id: string; url: string; title: string; agent: boolean };

export function BrowserSettingsView() {
  const status = useApi<BrowserStatus>("/browser/status", { pollMs: 3000, poll: () => true });
  const tabs = useApi<Tab[]>("/browser/tabs", { pollMs: 3000, poll: () => true });
  const [busy, setBusy] = useState<string | null>(null);
  const [minutes, setMinutes] = useState<string | null>(null);
  const s = status.data;

  const act = async (what: "start" | "stop" | "restart") => {
    setBusy(what);
    try {
      await api(`/browser/${what}`, { method: "POST" });
      status.reload();
      tabs.reload();
      notify(what === "stop" ? "Browser stopped. Sign-ins are kept." : what === "start" ? "Browser started" : "Browser restarted");
    } catch (error) {
      fail(error, `Could not ${what} the browser`);
    } finally {
      setBusy(null);
    }
  };
  const save = async (body: Record<string, unknown>) => {
    try {
      await api("/browser/settings", { method: "PUT", body });
      status.reload();
    } catch (error) {
      fail(error);
    }
  };

  return (
    <div className="flex flex-col gap-8">
      <section className="flex flex-col gap-3">
        <div>
          <h2 className="font-heading font-semibold text-xl">Agent browser</h2>
          <p className="max-w-xl text-muted-foreground text-sm">A real Chromium your agents use, running in Docker on its own virtual screen, so it never opens on your desktop. Watch it and take control in the Browser panel. Its sign-ins are saved, it starts when an agent needs it, and it closes itself after it has been idle.</p>
        </div>
        {status.error && <LoadError message={status.error} onRetry={status.reload} title="Browser status unavailable" />}
        {s && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card p-4">
            <StatusDot className="size-2.5" live={s.running} tone={s.running ? "success" : "neutral"} />
            <div className="flex min-w-0 flex-1 flex-col">
              <span className="font-medium text-sm">{s.running ? "Running" : "Off"}</span>
              <span className="text-muted-foreground text-xs">
                {s.running ? `In Docker (${s.container}) · ${s.tabs} ${s.tabs === 1 ? "tab" : "tabs"}` : "Nothing is running."}
              </span>
            </div>
            <div className="flex gap-2">
              {s.running ? (
                <>
                  <Button disabled={busy !== null} onClick={() => void act("restart")} size="sm" variant="outline"><RotateCcwIcon /> {busy === "restart" ? "Restarting…" : "Restart"}</Button>
                  <Button disabled={busy !== null} onClick={() => void act("stop")} size="sm" variant="outline"><SquareIcon /> {busy === "stop" ? "Stopping…" : "Stop"}</Button>
                </>
              ) : (
                <Button disabled={busy !== null} onClick={() => void act("start")} size="sm"><PlayIcon /> {busy === "start" ? "Starting…" : "Start"}</Button>
              )}
            </div>
          </div>
        )}
      </section>

      <section className="flex flex-col gap-3">
        <h3 className="font-medium text-sm">Close when idle</h3>
        <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (minutes !== null) void save({ idle_minutes: Number(minutes) }).then(() => setMinutes(null)); }}>
          <Input aria-label="Idle minutes" className="w-24" inputMode="numeric" onChange={(e) => setMinutes(e.target.value.replace(/\D/g, ""))} value={minutes ?? String(s?.idle_minutes ?? 20)} />
          <span className="text-sm">minutes</span>
          <Button disabled={minutes === null} size="sm" type="submit" variant="outline">Save</Button>
        </form>
        <p className="max-w-xl text-muted-foreground text-xs">After this long with no agent or person using it, the browser closes. Your sign-ins stay on disk. Use 0 to never close it.</p>
      </section>

      <section className="flex flex-col gap-3">
        <h3 className="font-medium text-sm">Open tabs</h3>
        {(tabs.data?.length ?? 0) === 0 ? <p className="text-muted-foreground text-sm">No tabs open.</p> : (
          <ul className="flex flex-col divide-y rounded-xl border bg-card">
            {tabs.data?.map((t) => (
              <li className="flex items-center gap-3 px-4 py-2 text-sm" key={t.id}>
                <code className="text-muted-foreground text-xs">{t.id}</code>
                <span className="min-w-0 flex-1 truncate">{t.title || t.url}</span>
                {t.agent && <span className="rounded-full bg-brand-soft px-2 py-0.5 text-xs">agent is here</span>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
