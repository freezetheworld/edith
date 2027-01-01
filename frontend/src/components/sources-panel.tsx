"use client";

// The Sources panel: every page and search result EDITH used, as it turns up. Each card has the site's icon and name, its
// [n] (what the agent cites), whether the page was read, and which search engines returned it. Slides in beside the chat like
// the browser does.

import { AlertTriangleIcon, CheckIcon, Loader2Icon, SearchIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { AgentFilter, Who, WhoStack } from "@/components/agent-filter";
import { SiteIcon } from "@/components/site-icon";
import type { Source } from "@/lib/agent";
import { dedupe, type SourceEntry, type SourceGroup } from "@/lib/crew-scope";
import { cn } from "@/lib/utils";

/** Engine ids come from the backend; several ids can be one engine (plain and browser DuckDuckGo). */
const ENGINE: Record<string, { label: string; dot: string }> = {
  google: { label: "Google", dot: "bg-blue-400" },
  brave: { label: "Brave", dot: "bg-orange-400" },
  "brave-api": { label: "Brave", dot: "bg-orange-400" },
  duckduckgo: { label: "DuckDuckGo", dot: "bg-red-400" },
  "duckduckgo-http": { label: "DuckDuckGo", dot: "bg-red-400" },
  wikipedia: { label: "Wikipedia", dot: "bg-zinc-300" },
  tavily: { label: "Tavily", dot: "bg-violet-400" },
  searxng: { label: "SearXNG", dot: "bg-emerald-400" },
};
const engineOf = (id: string) => ENGINE[id] ?? { label: id, dot: "bg-muted-foreground" };
const VIA: Record<string, string> = { render: "read in the browser", archive: "Wayback copy", reader: "reader copy" };

function enginesOf(source: Source) {
  const seen = new Map<string, { label: string; dot: string }>();
  for (const id of source.engines ?? []) seen.set(engineOf(id).label, engineOf(id));
  return [...seen.values()];
}

function StatusMark({ source }: { source: Source }) {
  if (source.status === "reading") return <Loader2Icon aria-label="Reading" className="size-3.5 shrink-0 text-info-foreground motion-safe:animate-spin" />;
  if (source.status === "read") return <CheckIcon aria-label="Read" className="anim-pop size-3.5 shrink-0 text-success-foreground" />;
  if (source.status === "failed") return <AlertTriangleIcon aria-label={source.error ?? "Could not read"} className="size-3.5 shrink-0 text-warning-foreground"><title>{source.error}</title></AlertTriangleIcon>;
  return null;
}

function Card({ entry, index, crew }: { entry: SourceEntry; index: number; crew: boolean }) {
  const { source, members } = entry;
  const engines = enginesOf(source);
  return (
    <a
      className="anim-rise group flex gap-2.5 rounded-lg border border-transparent p-2 text-start outline-none hover:border-border hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring"
      href={source.url}
      rel="noreferrer noopener"
      style={{ "--d": `${Math.min(index, 10) * 40}ms` } as React.CSSProperties}
      target="_blank"
    >
      <SiteIcon className="mt-0.5 size-7" domain={source.domain} />
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex items-center gap-1.5">
          <span className="min-w-0 flex-1 truncate font-medium text-sm group-hover:underline">{source.title || source.domain}</span>
          <StatusMark source={source} />
        </span>
        <span className="flex min-w-0 items-center gap-1.5 text-muted-foreground text-xs">
          <span className="shrink-0 rounded bg-brand/15 px-1 font-medium text-[0.65rem] text-brand tabular-nums" title={crew ? `Cited as [${source.n}] in ${members[0]?.name}'s answer` : "What the agent cites"}>{source.n}</span>
          <span className="truncate">
            {source.domain}
            {source.date ? ` · ${source.date.slice(0, 10)}` : ""}
          </span>
          {crew && <span className="ms-auto"><WhoStack members={members} /></span>}
        </span>
        {source.snippet && <span className="line-clamp-2 text-muted-foreground text-xs">{source.snippet}</span>}
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[0.62rem] text-muted-foreground">
          <span className="flex items-center gap-0.5" title={engines.map((e) => e.label).join(", ")}>
            {engines.map((e) => <span aria-hidden="true" className={cn("size-1.5 rounded-full", e.dot)} key={e.label} />)}
            {engines.length > 1 && <span className="ms-1">{engines.length} engines agree</span>}
          </span>
          {source.status === "read" && (
            <span className="text-success-foreground">
              read{source.chars ? ` · ${Math.round(source.chars / 100) / 10}k chars` : ""}
              {source.via && VIA[source.via] ? ` · ${VIA[source.via]}` : ""}
            </span>
          )}
          {source.status === "failed" && <span className="text-warning-foreground">couldn’t read</span>}
        </span>
      </span>
    </a>
  );
}

type View = "list" | "site" | "agent";

function Section({ title, hint, lead, children }: { title: string; hint?: string; lead?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="flex flex-col">
      <h3 className="sticky top-0 z-10 flex items-center gap-1.5 bg-card/95 px-2 py-1.5 font-medium text-xs backdrop-blur">
        {lead}
        <span className="min-w-0 truncate">{title}</span>
        {hint && <span className="ms-auto shrink-0 text-muted-foreground tabular-nums">{hint}</span>}
      </h3>
      <div className="flex flex-col gap-0.5">{children}</div>
    </section>
  );
}

/** The sources panel. One group is the chat itself; with a crew there is one group per agent, and the same page found by
 * several agents shows once with everyone who used it. Views: a plain list, grouped by site, or (with a crew) by agent. */
export function SourcesBody({ groups }: { groups: SourceGroup[] }) {
  const crew = groups.length > 1;
  const [engine, setEngine] = useState<string | null>(null);
  const [who, setWho] = useState("all");
  const [view, setView] = useState<View>("list");
  const scope = useMemo(() => (who === "all" ? groups : groups.filter((g) => g.member.key === who)), [groups, who]);
  const entries = useMemo(() => dedupe(scope), [scope]);
  const shownEntries = useMemo(() => {
    const filtered = engine ? entries.filter((e) => enginesOf(e.source).some((x) => x.label === engine)) : entries;
    return [...filtered].reverse(); // newest first
  }, [engine, entries]);
  const counts = useMemo(() => {
    const out = new Map<string, { label: string; dot: string; n: number }>();
    for (const e of entries) for (const x of enginesOf(e.source)) out.set(x.label, { ...x, n: (out.get(x.label)?.n ?? 0) + 1 });
    return [...out.values()].sort((a, b) => b.n - a.n);
  }, [entries]);
  const perAgent = Object.fromEntries(groups.map((g) => [g.member.key, g.sources.length]));
  const read = entries.filter((e) => e.source.status === "read").length;
  const searching = groups.filter((g) => g.live?.active);
  const sites = useMemo(() => {
    const by = new Map<string, SourceEntry[]>();
    for (const e of shownEntries) by.set(e.source.domain, [...(by.get(e.source.domain) ?? []), e]);
    return [...by.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
  }, [shownEntries]);
  const views: { id: View; label: string }[] = [{ id: "list", label: "List" }, { id: "site", label: "By site" }, ...(crew ? [{ id: "agent" as const, label: "By agent" }] : [])];
  let at = 0;
  // A chat numbers its sources per answer, so [10] can name two different pages; key by the page itself.
  const card = (e: SourceEntry) => <Card crew={crew} entry={e} index={at++} key={`${e.members[0]?.key}-${e.source.url}`} />;
  return (
    <>
      {searching.map((g) => (
        <p className="flex items-center gap-2 border-b bg-info/5 px-3 py-1.5 text-xs" key={g.member.key}>
          <SearchIcon className="size-3.5 shrink-0 text-info-foreground motion-safe:animate-pulse" />
          {crew && <Who member={g.member} />}
          <span className="shimmer-text min-w-0 flex-1 truncate">{g.live?.label || "Searching the web"}</span>
        </p>
      ))}
      <div className="flex flex-col gap-1.5 border-b px-3 py-2">
        <p className="truncate text-muted-foreground text-xs">
          {entries.length} {entries.length === 1 ? "source" : "sources"} · {read} read
          {crew && who === "all" ? ` · ${groups.filter((g) => g.sources.length).length} of ${groups.length} agents searched` : ""}
        </p>
        <div aria-label="Group sources" className="grid rounded-lg bg-muted p-0.5" role="group" style={{ gridTemplateColumns: `repeat(${views.length}, minmax(0, 1fr))` }}>
          {views.map((v) => (
            <button aria-pressed={view === v.id} className={cn("rounded-md px-2 py-0.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", view === v.id ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground")} key={v.id} onClick={() => setView(v.id)} type="button">
              {v.label}
            </button>
          ))}
        </div>
      </div>
      {crew && <AgentFilter counts={perAgent} total={dedupe(groups).length} label="Filter sources by agent" members={groups.map((g) => g.member)} onChange={setWho} value={who} />}
      {counts.length > 1 && (
        <div aria-label="Filter by search engine" className="flex gap-1 overflow-x-auto border-b px-3 py-2 [scrollbar-width:none]" role="group">
          <button aria-pressed={engine === null} className={cn("shrink-0 rounded-full border px-2 py-0.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", engine === null ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground")} onClick={() => setEngine(null)} type="button">
            All engines
          </button>
          {counts.map((c) => (
            <button aria-pressed={engine === c.label} className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", engine === c.label ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground")} key={c.label} onClick={() => setEngine(engine === c.label ? null : c.label)} type="button">
              <span aria-hidden="true" className={cn("size-1.5 rounded-full", c.dot)} />
              {c.label} {c.n}
            </button>
          ))}
        </div>
      )}
      <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto p-1.5">
        {shownEntries.length === 0 && (
          <p className="px-3 py-8 text-center text-muted-foreground text-sm">
            {entries.length === 0 ? (crew ? "Nobody has searched the web yet. Every page an agent reads shows up here, under the agent that used it." : "When EDITH searches the web, every page and result shows up here with where it came from.") : "No results from that engine."}
          </p>
        )}
        {view === "list" && shownEntries.map(card)}
        {view === "site" && sites.map(([domain, list]) => (
          <Section hint={String(list.length)} key={domain} lead={<SiteIcon className="size-4" domain={domain} />} title={domain}>{list.map(card)}</Section>
        ))}
        {view === "agent" && scope.map((g) => {
          const mine = shownEntries.filter((e) => e.members.some((m) => m.key === g.member.key));
          if (mine.length === 0) return null;
          return <Section hint={String(mine.length)} key={g.member.key} lead={<Who member={g.member} />} title={g.member.name}>{mine.map(card)}</Section>;
        })}
      </div>
    </>
  );
}
