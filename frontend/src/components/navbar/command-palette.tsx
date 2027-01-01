"use client";

import { BrainIcon, FileTextIcon, MessageSquareIcon, MoonIcon, PlusIcon, SearchIcon, SunIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Dialog, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Kbd } from "@/components/ui/kbd";
import { useTheme } from "@/hooks/use-theme";
import { useMonitor } from "@/components/monitor/monitor-host";
import { api } from "@/lib/api";
import { MONITOR_ITEMS } from "@/lib/monitor";
import { chatHref, NAV, NEW_CHAT_HREF, SETTINGS, SETTINGS_NAV } from "@/lib/nav";
import { cn } from "@/lib/utils";

type Command = { id: string; label: string; group: string; icon: React.ReactNode; keywords?: string; run: () => void };

const PaletteContext = createContext<() => void>(() => {});
export const useOpenPalette = () => useContext(PaletteContext);

export function CommandPaletteProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { setTheme } = useTheme();
  const monitor = useMonitor();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const [found, setFound] = useState<{ q: string; chats: { id: number; title: string; snippet: string }[]; memories: { id: number; text: string }[]; files: { path: string; snippet: string }[] } | null>(null);

  const show = useCallback(() => {
    setQuery("");
    setIndex(0);
    setOpen(true);
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        show();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [show]);

  // Chats, memories and vault files are searched on the server once you have typed two letters.
  useEffect(() => {
    const q = query.trim();
    if (!open || q.length < 2) return;
    const timer = setTimeout(async () => {
      try {
        const data = await api<{ chats: { id: number; title: string; snippet: string }[]; memories: { id: number; text: string }[]; files: { path: string; snippet: string }[] }>(`/search?q=${encodeURIComponent(q)}`);
        setFound({ q, ...data });
      } catch {
        setFound(null);
      }
    }, 200);
    return () => clearTimeout(timer);
  }, [query, open]);

  const remote = useMemo<Command[]>(() => {
    if (!found || found.q !== query.trim()) return [];
    const go = (href: string) => () => router.push(href);
    return [
      ...found.chats.map((c) => ({ id: `chat-${c.id}`, label: c.title + (c.snippet ? ` — ${c.snippet}` : ""), group: "Chat", icon: <MessageSquareIcon className="size-4" />, run: go(chatHref(c.id)) })),
      ...found.memories.map((m) => ({ id: `mem-${m.id}`, label: m.text, group: "Memory", icon: <BrainIcon className="size-4" />, run: go("/settings/memory") })),
      ...found.files.map((f) => ({ id: `file-${f.path}`, label: f.path + (f.snippet ? ` — ${f.snippet}` : ""), group: "Vault", icon: <FileTextIcon className="size-4" />, run: go(`/vault#${f.path}`) })),
    ];
  }, [found, query, router]);

  const commands = useMemo<Command[]>(() => {
    const go = (href: string) => () => router.push(href);
    return [
      { id: "new-chat", label: "New chat with the agent", group: "Actions", icon: <PlusIcon className="size-4" />, keywords: "start ask", run: go(NEW_CHAT_HREF) },
      ...[...NAV, SETTINGS, ...SETTINGS_NAV].map((item) => ({ id: item.href, label: item.label, group: "Go to", icon: <item.icon className="size-4" />, keywords: item.keywords, run: go(item.href) })),
      ...MONITOR_ITEMS.map((i) => ({ id: `monitor-${i.id}`, label: `AI analytics: ${i.label}`, group: "AI analytics", icon: <i.icon className="size-4" />, keywords: `${i.description} report stats`, run: () => monitor.open(i.id) })),
      { id: "theme-light", label: "Light theme", group: "Appearance", icon: <SunIcon className="size-4" />, run: () => setTheme("light") },
      { id: "theme-dark", label: "Dark theme", group: "Appearance", icon: <MoonIcon className="size-4" />, run: () => setTheme("dark") },
    ];
  }, [router, setTheme, monitor]);

  const matches = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return [...commands.filter((c) => words.every((w) => `${c.label} ${c.group} ${c.keywords ?? ""}`.toLowerCase().includes(w))), ...remote];
  }, [commands, query, remote]);

  const choose = (command: Command | undefined) => {
    if (!command) return;
    setOpen(false);
    command.run();
  };

  return (
    <PaletteContext.Provider value={show}>
      {children}
      <Dialog onOpenChange={setOpen} open={open}>
        <DialogPopup className="max-w-lg" showCloseButton={false}>
          <DialogTitle className="sr-only">Search</DialogTitle>
          <div className="flex items-center gap-2 border-b px-4 py-3">
            <SearchIcon className="size-4 shrink-0 text-muted-foreground" />
            <input
              aria-label="Search everything"
              autoFocus
              className="min-w-0 flex-1 bg-transparent text-sm outline-none"
              onChange={(event) => {
                setQuery(event.target.value);
                setIndex(0);
              }}
              onKeyDown={(event) => {
                if (event.key === "ArrowDown") setIndex((i) => Math.min(i + 1, matches.length - 1));
                else if (event.key === "ArrowUp") setIndex((i) => Math.max(i - 1, 0));
                else if (event.key === "Enter") choose(matches[index]);
                else return;
                event.preventDefault();
              }}
              placeholder="Search pages, chats, memories and notes…"
              value={query}
            />
            <Kbd>Esc</Kbd>
          </div>
          <ul className="max-h-80 overflow-y-auto p-2" role="listbox">
            {matches.length === 0 && <li className="px-3 py-6 text-center text-muted-foreground text-sm">Nothing matches “{query}”.</li>}
            {matches.map((command, i) => (
              <li aria-selected={i === index} key={command.id} role="option">
                <button
                  className={cn("flex w-full items-center gap-3 rounded-md px-3 py-2 text-start text-sm outline-none", i === index && "bg-accent")}
                  onClick={() => choose(command)}
                  onMouseMove={() => setIndex(i)}
                  type="button"
                >
                  {command.icon}
                  <span className="line-clamp-1 flex-1">{command.label}</span>
                  <span className="text-muted-foreground text-xs">{command.group}</span>
                </button>
              </li>
            ))}
          </ul>
        </DialogPopup>
      </Dialog>
    </PaletteContext.Provider>
  );
}
