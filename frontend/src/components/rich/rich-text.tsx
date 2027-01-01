"use client";

// How the agent's words are shown: GitHub-flavoured markdown with real tables (sort, filter, cards, copy as CSV), code
// blocks (copy, wrap, JSON tree), nested lists, checklists and quotes. Safe: it builds React elements, never HTML strings.

import { Fragment, useMemo } from "react";
import { inline } from "@/components/markdown";
import { parseRich } from "@/lib/rich-markdown";
import { cn } from "@/lib/utils";
import { CodeBlock } from "./code-block";
import { RichTable } from "./rich-table";

export function RichText({ source, className, streaming = false }: { source: string; className?: string; streaming?: boolean }) {
  const blocks = useMemo(() => parseRich(source, !streaming), [source, streaming]);
  return (
    <div className={cn("flex min-w-0 flex-col gap-2.5 text-sm leading-relaxed [overflow-wrap:anywhere]", className)}>
      {blocks.map((block, index) => {
        const key = `b${index}`;
        switch (block.kind) {
          case "h":
            return block.level <= 2 ? (
              <h3 className="mt-1 font-heading font-semibold text-base" key={key}>{inline(block.text, key)}</h3>
            ) : (
              <h4 className="mt-0.5 font-semibold" key={key}>{inline(block.text, key)}</h4>
            );
          case "hr":
            return <hr className="my-1" key={key} />;
          case "table":
            return <RichTable align={block.align} header={block.header} key={key} rows={block.rows} />;
          case "code":
            return <CodeBlock key={key} lang={block.lang} open={block.open} text={block.text} />;
          case "quote":
            return (
              <blockquote className="border-s-2 ps-3 text-muted-foreground" key={key}>
                {block.lines.map((line, at) => <p key={at}>{inline(line, `${key}-${at}`)}</p>)}
              </blockquote>
            );
          case "ul":
          case "ol": {
            const List = block.kind === "ol" ? "ol" : "ul";
            return (
              <List className="flex flex-col gap-0.5" key={key}>
                {block.items.map((item, at) => (
                  <li className="flex items-start gap-2" key={at} style={{ marginInlineStart: item.depth * 18 }}>
                    {item.checked !== null ? (
                      <input aria-label={item.checked ? "Done" : "Not done"} checked={item.checked} className="mt-1" disabled readOnly type="checkbox" />
                    ) : (
                      <span aria-hidden="true" className="w-4 shrink-0 text-end text-muted-foreground">{block.kind === "ol" ? `${at + 1}.` : "•"}</span>
                    )}
                    <span className={cn(item.checked && "text-muted-foreground line-through")}>{inline(item.text, `${key}-${at}`)}</span>
                  </li>
                ))}
              </List>
            );
          }
          default:
            return <p key={key}>{block.lines.map((line, at) => <Fragment key={at}>{at > 0 && <br />}{inline(line, `${key}-${at}`)}</Fragment>)}</p>;
        }
      })}
    </div>
  );
}
