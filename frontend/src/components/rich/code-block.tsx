"use client";

import { WrapTextIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { SegmentedControl } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { cn } from "@/lib/utils";
import { CopyButton } from "./copy-button";
import { JsonTree } from "./json-tree";

type JsonMode = "pretty" | "tree" | "raw";

const TOKEN = /("(?:\\.|[^"\\])*"\s*:?|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;

function highlight(json: string) {
  return json.split(TOKEN).map((part, i) => {
    if (i % 2 === 0) return part;
    if (part.startsWith('"')) return <span className={part.trimEnd().endsWith(":") ? "text-foreground" : "text-success-foreground"} key={i}>{part}</span>;
    if (/^(true|false|null)$/.test(part)) return <span className="text-muted-foreground" key={i}>{part}</span>;
    return <span className="text-warning-foreground" key={i}>{part}</span>;
  });
}

export function CodeBlock({ lang, text, open }: { lang: string; text: string; open: boolean }) {
  const parsed = useMemo(() => {
    if (open || !(lang === "json" || /^[[{]/.test(text.trim()))) return undefined;
    try {
      return JSON.parse(text) as unknown;
    } catch {
      return undefined;
    }
  }, [lang, text, open]);
  const isJson = parsed !== undefined && typeof parsed === "object" && parsed !== null;
  const [mode, setMode] = useLocalSetting<JsonMode>("json-mode", "pretty");
  const [wrap, setWrap] = useState(false);
  const pretty = useMemo(() => (isJson ? JSON.stringify(parsed, null, 2) : text), [isJson, parsed, text]);
  const shown = isJson && mode === "pretty" ? pretty : text;

  return (
    <figure className="overflow-hidden rounded-lg border bg-muted/40">
      <figcaption className="flex items-center justify-between gap-2 border-b bg-muted/60 px-3 py-1">
        <span className="text-muted-foreground text-xs">{lang || "text"}</span>
        <span className="flex items-center gap-1">
          {isJson && (
            <SegmentedControl
              aria-label="JSON view"
              onValueChange={setMode}
              options={[
                { value: "pretty", label: "Formatted" },
                { value: "tree", label: "Tree" },
                { value: "raw", label: "Raw" },
              ]}
              size="sm"
              value={mode}
            />
          )}
          {!(isJson && mode === "tree") && (
            <Button aria-label="Wrap lines" aria-pressed={wrap} onClick={() => setWrap(!wrap)} size="icon-xs" variant={wrap ? "secondary" : "ghost"}>
              <WrapTextIcon />
            </Button>
          )}
          <CopyButton text={isJson && mode !== "raw" ? pretty : text} />
        </span>
      </figcaption>
      {isJson && mode === "tree" ? (
        <JsonTree value={parsed} />
      ) : (
        <pre className={cn("max-h-[28rem] overflow-auto p-3 font-mono text-xs leading-relaxed", wrap ? "whitespace-pre-wrap [overflow-wrap:anywhere]" : "whitespace-pre")}>
          <code>{isJson && mode === "pretty" ? highlight(shown) : shown}</code>
        </pre>
      )}
    </figure>
  );
}
