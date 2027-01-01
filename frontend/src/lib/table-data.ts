// Turning a markdown table into other shapes (CSV, JSON, markdown), and sorting it sensibly.

import type { Align } from "./rich-markdown.ts";

/** The visible text of a cell: [label](url) becomes label, and emphasis marks go. */
export function plain(cell: string): string {
  return cell
    .replace(/\[([^\]]+)\]\([^)\s]+\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/(?<!\*)\*([^*\s][^*]*)\*(?!\*)/g, "$1")
    .replace(/~~([^~]+)~~/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .trim();
}

/** The first link in a cell, if there is one (for the cards view and CSV link columns). */
export function linkOf(cell: string): string | null {
  return /\[[^\]]*\]\((https?:\/\/[^)\s]+)\)/.exec(cell)?.[1] ?? /(https?:\/\/[^\s)]+)/.exec(cell)?.[1] ?? null;
}

const NUMBER = /^[-+]?[$€£]?\s?\d[\d,]*(\.\d+)?\s?([kKmMbB]|%)?$/;

export function toNumber(cell: string): number | null {
  const text = plain(cell).replace(/\s/g, "");
  if (!NUMBER.test(text)) return null;
  const n = Number.parseFloat(text.replace(/[^0-9.+-]/g, ""));
  if (Number.isNaN(n)) return null;
  const unit = text.slice(-1).toLowerCase();
  return unit === "k" ? n * 1e3 : unit === "m" ? n * 1e6 : unit === "b" ? n * 1e9 : n;
}

/** A column is numeric when most of its filled cells are numbers; those columns right-align and sort numerically. */
export function numericColumns(header: string[], rows: string[][]): boolean[] {
  return header.map((_, c) => {
    const filled = rows.map((r) => r[c] ?? "").filter((v) => plain(v) !== "");
    return filled.length > 0 && filled.filter((v) => toNumber(v) !== null).length / filled.length >= 0.7;
  });
}

export function sortRows(rows: string[][], column: number, direction: "asc" | "desc", numeric: boolean): string[][] {
  const sign = direction === "asc" ? 1 : -1;
  return rows
    .map((row, index) => ({ row, index }))
    .sort((a, b) => {
      const x = a.row[column] ?? "";
      const y = b.row[column] ?? "";
      let cmp: number;
      if (numeric) {
        const nx = toNumber(x);
        const ny = toNumber(y);
        cmp = nx === null ? (ny === null ? 0 : 1) : ny === null ? -1 : nx - ny; // blanks always last
        if (nx === null || ny === null) return cmp || a.index - b.index;
      } else cmp = plain(x).localeCompare(plain(y), undefined, { numeric: true, sensitivity: "base" });
      return cmp * sign || a.index - b.index;
    })
    .map((entry) => entry.row);
}

const csvCell = (value: string) => (/[",\n\r]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value);

/** CSV keeps links: a cell like [Acme](https://acme.io) becomes "Acme (https://acme.io)". */
function exportText(cell: string): string {
  const url = linkOf(cell);
  const text = plain(cell);
  return url && !text.includes(url) ? `${text} (${url})` : text;
}

export function toCSV(header: string[], rows: string[][]): string {
  return [header, ...rows].map((r) => r.map((c) => csvCell(exportText(c))).join(",")).join("\n");
}

export function toTSV(header: string[], rows: string[][]): string {
  return [header, ...rows].map((r) => r.map((c) => exportText(c).replace(/[\t\n]/g, " ")).join("\t")).join("\n");
}

export function toJSONRows(header: string[], rows: string[][]): string {
  return JSON.stringify(
    rows.map((r) => Object.fromEntries(header.map((h, i) => [plain(h) || `column${i + 1}`, exportText(r[i] ?? "")]))),
    null,
    2,
  );
}

export function toMarkdown(header: string[], align: Align[], rows: string[][]): string {
  const cell = (c: string) => c.replace(/\|/g, "\\|");
  const divider = align.map((a) => (a === "center" ? ":---:" : a === "right" ? "---:" : a === "left" ? ":---" : "---"));
  return [header, divider, ...rows].map((r) => `| ${r.map(cell).join(" | ")} |`).join("\n");
}
