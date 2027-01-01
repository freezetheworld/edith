"use client";

import { ArrowDownIcon, ArrowUpIcon, ChevronsUpDownIcon, ClipboardCopyIcon, DownloadIcon, MaximizeIcon, SearchIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { SegmentedControl } from "@/components/kit";
import { inline } from "@/components/markdown";
import { notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Menu, MenuItem, MenuPopup, MenuTrigger } from "@/components/ui/menu";
import { useLocalSetting } from "@/hooks/use-local-setting";
import type { Align } from "@/lib/rich-markdown";
import { numericColumns, plain, sortRows, toCSV, toJSONRows, toMarkdown, toTSV } from "@/lib/table-data";
import { cn } from "@/lib/utils";
import { CopyButton, copyText } from "./copy-button";

type Mode = "table" | "cards" | "markdown";
type Density = "comfortable" | "compact";
type Sort = { column: number; direction: "asc" | "desc" } | null;

const ALIGN: Record<string, string> = { right: "text-end", center: "text-center", left: "text-start" };

export function RichTable({ header, align, rows }: { header: string[]; align: Align[]; rows: string[][] }) {
  const [mode, setMode] = useLocalSetting<Mode>("table-mode", "table");
  const [density, setDensity] = useLocalSetting<Density>("table-density", "comfortable");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>(null);
  const [expanded, setExpanded] = useState(false);

  const numeric = useMemo(() => numericColumns(header, rows), [header, rows]);
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    let out = q ? rows.filter((r) => r.some((c) => plain(c).toLowerCase().includes(q))) : rows;
    if (sort) out = sortRows(out, sort.column, sort.direction, numeric[sort.column] ?? false);
    return out;
  }, [rows, query, sort, numeric]);

  const cycle = (column: number) =>
    setSort((s) => (s?.column !== column ? { column, direction: "asc" } : s.direction === "asc" ? { column, direction: "desc" } : null));

  const copy = async (what: string, text: string) => {
    if (await copyText(text)) notify(`Copied ${visible.length} rows as ${what}`);
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([toCSV(header, visible)], { type: "text/csv" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: "table.csv" });
    link.click();
    URL.revokeObjectURL(url);
  };

  const body = (large: boolean) => (
    <div className="flex min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b px-2 py-1.5">
        <span className="ps-1 text-muted-foreground text-xs tabular-nums">
          {visible.length === rows.length ? `${rows.length} rows` : `${visible.length} of ${rows.length} rows`}
        </span>
        {rows.length > 5 && (
          <label className="relative">
            <SearchIcon className="pointer-events-none absolute start-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              aria-label="Filter rows"
              className="h-7 w-36 rounded-md border bg-background ps-7 pe-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Filter…"
              value={query}
            />
          </label>
        )}
        <span className="ms-auto flex flex-wrap items-center gap-1">
          <SegmentedControl
            aria-label="View"
            onValueChange={setMode}
            options={[
              { value: "table", label: "Table" },
              { value: "cards", label: "Cards" },
              { value: "markdown", label: "Markdown" },
            ]}
            size="sm"
            value={mode}
          />
          {mode === "table" && (
            <SegmentedControl
              aria-label="Row height"
              onValueChange={setDensity}
              options={[
                { value: "comfortable", label: "Roomy" },
                { value: "compact", label: "Tight" },
              ]}
              size="sm"
              value={density}
            />
          )}
          <Menu>
            <MenuTrigger render={<Button size="xs" variant="ghost" />}>
              <ClipboardCopyIcon /> Copy as
            </MenuTrigger>
            <MenuPopup align="end">
              <MenuItem onClick={() => void copy("CSV", toCSV(header, visible))}>CSV</MenuItem>
              <MenuItem onClick={() => void copy("a spreadsheet paste", toTSV(header, visible))}>Spreadsheet (Sheets, Excel)</MenuItem>
              <MenuItem onClick={() => void copy("markdown", toMarkdown(header, align, visible))}>Markdown</MenuItem>
              <MenuItem onClick={() => void copy("JSON", toJSONRows(header, visible))}>JSON</MenuItem>
            </MenuPopup>
          </Menu>
          <Button aria-label="Download CSV" onClick={download} size="icon-xs" variant="ghost">
            <DownloadIcon />
          </Button>
          {!large && (
            <Button aria-label="Expand table" onClick={() => setExpanded(true)} size="icon-xs" variant="ghost">
              <MaximizeIcon />
            </Button>
          )}
        </span>
      </div>

      {visible.length === 0 && <p className="px-3 py-6 text-center text-muted-foreground text-sm">No rows match “{query}”.</p>}

      {visible.length > 0 && mode === "table" && (
        <div className={cn("overflow-auto", large ? "max-h-[70vh]" : "max-h-[26rem]")}>
          <table className="w-full border-separate border-spacing-0 text-sm">
            <thead className="sticky top-0 z-10 bg-muted">
              <tr>
                {header.map((h, c) => {
                  const dir = sort?.column === c ? sort.direction : null;
                  const a = align[c] ?? (numeric[c] ? "right" : "left");
                  return (
                    <th aria-sort={dir ? (dir === "asc" ? "ascending" : "descending") : "none"} className={cn("border-b font-medium", ALIGN[a])} key={c} scope="col">
                      <button
                        className={cn("flex w-full items-center gap-1 whitespace-nowrap px-3 py-2 outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset", a === "right" ? "justify-end" : a === "center" ? "justify-center" : "")}
                        onClick={() => cycle(c)}
                        type="button"
                      >
                        {inline(h, `h${c}`)}
                        {dir === "asc" ? <ArrowUpIcon className="size-3" /> : dir === "desc" ? <ArrowDownIcon className="size-3" /> : <ChevronsUpDownIcon className="size-3 opacity-40" />}
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody key={`${sort?.column}-${sort?.direction}`}>
              {visible.map((row, r) => (
                <tr className="anim-rise hover:bg-accent/40" key={r} style={{ "--d": `${Math.min(r, 14) * 28}ms` } as React.CSSProperties}>
                  {row.map((cell, c) => (
                    <td
                      className={cn("border-b px-3 align-top [overflow-wrap:anywhere]", density === "compact" ? "py-1" : "py-2", ALIGN[align[c] ?? (numeric[c] ? "right" : "left")], numeric[c] && "tabular-nums", c === 0 && "font-medium", c > 0 && !numeric[c] && "min-w-[7rem]")}
                      key={c}
                    >
                      {inline(cell, `r${r}c${c}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {visible.length > 0 && mode === "cards" && (
        <ul className={cn("grid gap-2 overflow-auto p-2 sm:grid-cols-2", large ? "max-h-[70vh] lg:grid-cols-3" : "max-h-[26rem]")}>
          {visible.map((row, r) => (
            <li className="anim-rise hover-lift flex flex-col gap-1.5 rounded-lg border bg-card p-3" key={r} style={{ "--d": `${Math.min(r, 10) * 40}ms` } as React.CSSProperties}>
              <span className="font-medium text-sm [overflow-wrap:anywhere]">{inline(row[0] ?? "", `t${r}`)}</span>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                {row.slice(1).map((cell, c) =>
                  plain(cell) ? (
                    <div className="contents" key={c}>
                      <dt className="text-muted-foreground">{plain(header[c + 1] ?? "")}</dt>
                      <dd className="[overflow-wrap:anywhere]">{inline(cell, `c${r}-${c}`)}</dd>
                    </div>
                  ) : null,
                )}
              </dl>
            </li>
          ))}
        </ul>
      )}

      {visible.length > 0 && mode === "markdown" && (
        <pre className={cn("overflow-auto whitespace-pre p-3 font-mono text-xs", large ? "max-h-[70vh]" : "max-h-[26rem]")}>{toMarkdown(header, align, visible)}</pre>
      )}
    </div>
  );

  return (
    <>
      <figure className="overflow-hidden rounded-lg border bg-card">{body(false)}</figure>
      <Dialog onOpenChange={setExpanded} open={expanded}>
        <DialogPopup className="max-w-6xl">
          <DialogTitle className="sr-only">Table</DialogTitle>
          <div className="pt-8">{body(true)}</div>
        </DialogPopup>
      </Dialog>
    </>
  );
}

export { CopyButton };
