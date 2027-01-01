"use client";

// The numbered sources of the chat on screen, so a [1] in the agent's answer can become a link to the page it came from.

import { createContext, useContext } from "react";
import { WebSearchCitation, type WebSource } from "@/components/ui/web-search";
import type { Source } from "@/lib/agent";

export const SourcesContext = createContext<Record<number, Source>>({});

/** A source as the Web Search component takes it. Favicons come through our own backend, so no third party learns what the agent reads. */
export function toWebSource(source: Source): WebSource {
  const domain = source.domain.replace(/^www\./, "");
  return { id: String(source.n), title: source.title || domain, url: source.url, snippet: source.snippet, favicon: domain ? `/api/v1/web/favicon?domain=${encodeURIComponent(domain)}` : undefined };
}

export function Citation({ n }: { n: number }) {
  const source = useContext(SourcesContext)[n];
  if (!source) return <>[{n}]</>;
  return <WebSearchCitation className="mx-0.5" index={n} source={toWebSource(source)} />;
}
