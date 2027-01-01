"use client";

// A real terminal for each shell the agent uses: this computer, each background process, each machine. Watch-only: keys typed
// here go nowhere, though selecting and copying work as usual.

import "@xterm/xterm/css/xterm.css";
import type { FitAddon } from "@xterm/addon-fit";
import type { Terminal } from "@xterm/xterm";
import { useEffect, useMemo, useRef, useState } from "react";
import type { TerminalRun } from "@/lib/agent";
import type { Member } from "@/lib/crew-scope";
import { cn } from "@/lib/utils";
import { transcript } from "./transcript";

type Tab = { key: string; label: string; shell: string; runs: TerminalRun[]; running: boolean };

function tabsOf(runs: TerminalRun[], members: Member[]): Tab[] {
  const crew = members.length > 1;
  const nameOf = new Map(members.map((m) => [m.chat, m.main ? "" : m.name]));
  const tabs = new Map<string, Tab>();
  for (const run of runs) {
    const who = crew ? (nameOf.get(run.session_id) ?? "") : "";
    const key = `${who}|${run.shell}`;
    const tab = tabs.get(key) ?? { key, label: who ? `${who}: ${run.shell}` : run.shell, shell: run.shell, runs: [], running: false };
    tab.runs.push(run);
    tab.running ||= run.running;
    tabs.set(key, tab);
  }
  return [...tabs.values()];
}

function Screen({ text }: { text: string }) {
  const host = useRef<HTMLDivElement>(null);
  const term = useRef<Terminal | null>(null);
  const written = useRef("");
  const latest = useRef(text);

  const show = (next: string) => {
    const t = term.current;
    if (!t) return;
    if (next.startsWith(written.current)) t.write(next.slice(written.current.length));
    else {
      t.reset();
      t.write(next);
    }
    written.current = next;
  };

  useEffect(() => {
    let gone = false;
    let cleanup = () => {};
    void (async () => {
      // Only in the browser: the terminal needs a page to draw on.
      const [{ Terminal }, { FitAddon }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit")]);
      if (gone || !host.current) return;
      const t = new Terminal({
        convertEol: true,
        cursorBlink: true,
        disableStdin: true,
        fontFamily: "ui-monospace, 'JetBrains Mono', 'Cascadia Code', Menlo, Consolas, monospace",
        fontSize: 12,
        lineHeight: 1.25,
        scrollback: 10_000,
        theme: { background: "#0a0a0c", foreground: "#d4d4d8", cursor: "#34d399", selectionBackground: "#3f3f46" },
      });
      const fit: FitAddon = new FitAddon();
      t.loadAddon(fit);
      t.open(host.current);
      term.current = t;
      const resize = new ResizeObserver(() => {
        if (host.current?.offsetWidth) fit.fit();
      });
      resize.observe(host.current);
      fit.fit();
      show(latest.current);
      cleanup = () => {
        resize.disconnect();
        t.dispose();
        term.current = null;
        written.current = "";
      };
    })();
    return () => {
      gone = true;
      cleanup();
    };
  }, []);

  useEffect(() => {
    latest.current = text;
    show(text);
  }, [text]);

  return <div aria-label="Terminal" className="h-full min-h-0 w-full bg-[#0a0a0c] p-2" ref={host} />;
}

export function TerminalBody({ runs, members }: { runs: TerminalRun[]; members: Member[] }) {
  const tabs = useMemo(() => tabsOf(runs, members), [runs, members]);
  const [picked, setPicked] = useState<string | null>(null);
  // Until you pick a tab, it follows whichever shell is working.
  const newest = runs[runs.length - 1];
  const following = tabs.find((t) => t.runs.includes(newest as TerminalRun));
  const tab = tabs.find((t) => t.key === picked) ?? following;
  const text = useMemo(() => (tab ? transcript(tab.runs) : ""), [tab]);

  if (!tab) return <p className="px-6 py-8 text-center text-muted-foreground text-xs">When EDITH runs a command, its terminal shows up here.</p>;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {tabs.length > 1 && (
        <div className="flex gap-0.5 overflow-x-auto border-t bg-[#0a0a0c] px-1 pt-1" role="tablist">
          {tabs.map((t) => (
            <button
              aria-selected={t.key === tab.key}
              className={cn("flex shrink-0 items-center gap-1.5 rounded-t-md px-2.5 py-1 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", t.key === tab.key ? "bg-zinc-800 text-zinc-100" : "text-zinc-500 hover:text-zinc-300")}
              key={t.key}
              onClick={() => setPicked(t.key)}
              role="tab"
              type="button"
            >
              {t.running && <span aria-hidden="true" className="size-1.5 rounded-full bg-emerald-400 motion-safe:animate-pulse" />}
              {t.label}
            </button>
          ))}
        </div>
      )}
      <div className="min-h-0 flex-1 border-t">
        <Screen key={tab.key} text={text} />
      </div>
    </div>
  );
}
