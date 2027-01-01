"use client";

// A panel the agent published itself (panel_publish): markdown, a table of rows, an allowlisted embedded page, or an HTML
// artifact. The content is read from the server, so a panel that shows a vault note follows the note.

import { useMemo } from "react";
import { RichTable } from "@/components/rich/rich-table";
import { RichText } from "@/components/rich/rich-text";
import { useApi } from "@/hooks/use-api";

type Custom = { kind: string; title: string; content: string };

/** The same allowlist the backend checks (features/panels/publish.py); checked again here so a stored file can't widen it. */
export const IFRAME_HOSTS = ["youtube-nocookie.com", "docs.google.com", "maps.google.com", "wikipedia.org", "github.com"];

export function allowedFrame(src: string): boolean {
  try {
    const url = new URL(src);
    return url.protocol === "https:" && IFRAME_HOSTS.some((h) => url.hostname === h || url.hostname.endsWith(`.${h}`));
  } catch {
    return false;
  }
}

function tableOf(content: string): { header: string[]; rows: string[][] } | null {
  try {
    const rows: unknown = JSON.parse(content);
    if (!Array.isArray(rows) || !rows.every((r) => r && typeof r === "object" && !Array.isArray(r))) return null;
    const header = [...new Set(rows.flatMap((r) => Object.keys(r as object)))];
    const cell = (v: unknown) => (v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v));
    return { header, rows: rows.map((r) => header.map((h) => cell((r as Record<string, unknown>)[h]))) };
  } catch {
    return null;
  }
}

const Note = ({ children }: { children: React.ReactNode }) => (
  <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-muted-foreground">{children}</div>
);

/** `version` changes when the agent publishes the panel again, so the content is read again. */
export function GenericPanel({ id, version }: { id: string; version: number }) {
  const api = useApi<Custom>(`/agent/panels/custom/${encodeURIComponent(id)}`, { live: version });
  const data = api.data;
  const table = useMemo(() => (data?.kind === "table" ? tableOf(data.content) : null), [data]);
  if (!data) return <Note>{api.error ? "This panel could not be loaded." : "Loading…"}</Note>;
  if (data.kind === "markdown") {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        <RichText source={data.content} />
      </div>
    );
  }
  if (data.kind === "table") {
    if (!table) return <Note>The table&apos;s rows are not a JSON list of objects.</Note>;
    return (
      <div className="min-h-0 flex-1 overflow-auto px-3 pb-3">
        <RichTable align={table.header.map(() => null)} header={table.header} rows={table.rows} />
      </div>
    );
  }
  if (data.kind === "iframe") {
    if (!allowedFrame(data.content)) return <Note>That page is not on the list of sites a panel may embed.</Note>;
    return (
      <iframe
        className="min-h-0 w-full flex-1 border-0 bg-background"
        referrerPolicy="no-referrer"
        sandbox="allow-scripts allow-same-origin allow-popups allow-presentation"
        src={data.content}
        title={data.title}
      />
    );
  }
  if (data.kind === "artifact") {
    // allow-scripts only, never allow-same-origin: the page runs with an opaque origin and can't reach the dashboard or its token.
    return <iframe className="min-h-0 w-full flex-1 border-0 bg-white" sandbox="allow-scripts" srcDoc={data.content} title={data.title} />;
  }
  return <Note>This dashboard can&apos;t show a {data.kind} panel.</Note>;
}
