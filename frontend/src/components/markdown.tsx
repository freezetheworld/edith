// Inline markdown for agent text: **bold**, *italic*, ~~strike~~, `code`, links and [n] citations. It builds React
// elements (no HTML strings), and links must be http(s). Block-level parsing lives in lib/rich-markdown.ts.

import { Fragment } from "react";
import { Citation } from "@/components/sources-context";

const INLINE = /(\[\d{1,3}\](?!\()|\*\*[^*]+\*\*|~~[^~]+~~|\*[^*\s][^*]*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

const safeUrl = (url: string) => (/^https?:\/\//i.test(url) ? url : null);

export function inline(text: string, keyPrefix: string): React.ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((part, index) => {
    const key = `${keyPrefix}-${index}`;
    if (part.startsWith("~~") && part.endsWith("~~") && part.length > 4) return <del className="text-muted-foreground" key={key}>{part.slice(2, -2)}</del>;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) return <strong key={key}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) return <code className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]" key={key}>{part.slice(1, -1)}</code>;
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) return <em key={key}>{part.slice(1, -1)}</em>;
    const cite = /^\[(\d{1,3})\]$/.exec(part);
    if (cite) return <Citation key={key} n={Number(cite[1])} />;
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
    const href = link ? safeUrl(link[2]!) : /^https?:\/\//.test(part) ? part : null;
    if (href) {
      return (
        <a className="text-info-foreground underline underline-offset-2 hover:no-underline" href={href} key={key} rel="noreferrer noopener" target="_blank">
          {link ? link[1] : part}
        </a>
      );
    }
    return <Fragment key={key}>{part}</Fragment>;
  });
}

