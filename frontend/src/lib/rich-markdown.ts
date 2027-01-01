// A GitHub-flavoured markdown block parser for agent output: headings, paragraphs, nested lists and checklists, quotes,
// fenced code (with language), tables (with alignment), rules. It tolerates text that is still streaming in: an
// unterminated code fence stays code (open=true) and a table is a table as soon as its header and divider arrive.

export type Align = "left" | "right" | "center" | null;

export type ListItem = { text: string; checked: boolean | null; depth: number };

export type Block =
  | { kind: "p"; lines: string[] }
  | { kind: "h"; level: number; text: string }
  | { kind: "ul" | "ol"; items: ListItem[] }
  | { kind: "quote"; lines: string[] }
  | { kind: "code"; lang: string; text: string; open: boolean }
  | { kind: "table"; header: string[]; align: Align[]; rows: string[][] }
  | { kind: "hr" };

/** Split one table row into cells: pipes inside `code` or escaped as \| do not split. */
export function splitRow(line: string): string[] {
  let text = line.trim();
  if (text.startsWith("|")) text = text.slice(1);
  if (text.endsWith("|") && !text.endsWith("\\|")) text = text.slice(0, -1);
  const cells: string[] = [];
  let current = "";
  let inCode = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!;
    if (ch === "\\" && text[i + 1] === "|") {
      current += "|";
      i++;
    } else if (ch === "`") {
      inCode = !inCode;
      current += ch;
    } else if (ch === "|" && !inCode) {
      cells.push(current.trim());
      current = "";
    } else current += ch;
  }
  cells.push(current.trim());
  return cells;
}

const DIVIDER = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

const isDivider = (line: string | undefined) => !!line && line.includes("|") && DIVIDER.test(line);
const looksLikeRow = (line: string | undefined) => !!line && line.trim() !== "" && line.includes("|");

function alignOf(cell: string): Align {
  const left = cell.startsWith(":");
  const right = cell.endsWith(":");
  return left && right ? "center" : right ? "right" : left ? "left" : null;
}

function parseUncached(source: string): Block[] {
  const blocks: Block[] = [];
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  let para: string[] = [];
  const flush = () => {
    if (para.length) blocks.push({ kind: "p", lines: para });
    para = [];
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!;

    const fence = /^\s*(```+|~~~+)\s*([\w+#.-]*)\s*$/.exec(line);
    if (fence) {
      flush();
      const body: string[] = [];
      let closed = false;
      while (++i < lines.length) {
        if (lines[i]!.trim().startsWith(fence[1]!.slice(0, 3))) {
          closed = true;
          break;
        }
        body.push(lines[i]!);
      }
      blocks.push({ kind: "code", lang: (fence[2] ?? "").toLowerCase(), text: body.join("\n"), open: !closed });
      continue;
    }

    if (looksLikeRow(line) && isDivider(lines[i + 1]) && splitRow(line).length === splitRow(lines[i + 1]!).length) {
      flush();
      const header = splitRow(line);
      const align = splitRow(lines[i + 1]!).map(alignOf);
      const rows: string[][] = [];
      i += 1;
      while (i + 1 < lines.length && looksLikeRow(lines[i + 1])) {
        const cells = splitRow(lines[++i]!);
        while (cells.length < header.length) cells.push("");
        rows.push(cells.slice(0, header.length));
      }
      blocks.push({ kind: "table", header, align, rows });
      continue;
    }

    if (!line.trim()) {
      flush();
      continue;
    }

    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      flush();
      blocks.push({ kind: "h", level: heading[1]!.length, text: heading[2]!.replace(/\s+#+\s*$/, "") });
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      flush();
      blocks.push({ kind: "hr" });
      continue;
    }

    const bullet = /^(\s*)[-*+]\s+(?:\[( |x|X)\]\s+)?(.*)$/.exec(line);
    const numbered = /^(\s*)\d+[.)]\s+(.*)$/.exec(line);
    if (bullet || numbered) {
      flush();
      const kind = bullet ? "ul" : "ol";
      const indent = (bullet ? bullet[1]! : numbered![1]!).replace(/\t/g, "  ").length;
      const item: ListItem = {
        text: bullet ? bullet[3]! : numbered![2]!,
        checked: bullet && bullet[2] !== undefined ? bullet[2] !== " " : null,
        depth: Math.min(Math.floor(indent / 2), 3),
      };
      const last = blocks.at(-1);
      if (last?.kind === kind) last.items.push(item);
      else blocks.push({ kind, items: [item] });
      continue;
    }

    if (line.startsWith(">")) {
      flush();
      const text = line.replace(/^>\s?/, "");
      const last = blocks.at(-1);
      if (last?.kind === "quote") last.lines.push(text);
      else blocks.push({ kind: "quote", lines: [text] });
      continue;
    }

    const last = blocks.at(-1);
    if (!para.length && /^\s{2,}\S/.test(line) && (last?.kind === "ul" || last?.kind === "ol")) {
      last.items.at(-1)!.text += ` ${line.trim()}`; // a wrapped list item
      continue;
    }
    para.push(line);
  }
  flush();
  return blocks;
}

// Finished messages are parsed once: a small LRU keyed by the text, so re-rendering a long chat does not re-parse it.
const CACHE_SIZE = 300;
const cache = new Map<string, Block[]>();

export function parseRich(source: string, cached = true): Block[] {
  if (!cached) return parseUncached(source); // text still streaming in: every version is new, so do not fill the cache with them
  const hit = cache.get(source);
  if (hit) {
    cache.delete(source); // move to the newest end
    cache.set(source, hit);
    return hit;
  }
  const blocks = parseUncached(source);
  cache.set(source, blocks);
  if (cache.size > CACHE_SIZE) cache.delete(cache.keys().next().value!);
  return blocks;
}

export const hasRichBlocks = (source: string) => parseRich(source).some((b) => b.kind === "table" || b.kind === "code");
