import assert from "node:assert/strict";
import { test } from "node:test";
import { parseRich, splitRow } from "../src/lib/rich-markdown.ts";
import { numericColumns, sortRows, toCSV, toNumber, toMarkdown } from "../src/lib/table-data.ts";

const TABLE = `Found these:

| Name | Role | Salary |
|:-----|:----:|-------:|
| [Acme](https://acme.io) | Next.js dev | $120k |
| Beta, Inc. | "Lead" \\| staff | $95,000 |
| Gamma | Dev | n/a |

Done.`;

test("parses a table with alignment and keeps surrounding paragraphs", () => {
  const blocks = parseRich(TABLE);
  assert.deepEqual(blocks.map((b) => b.kind), ["p", "table", "p"]);
  const table = blocks[1]!;
  assert.ok(table.kind === "table");
  assert.deepEqual(table.align, ["left", "center", "right"]);
  assert.equal(table.rows.length, 3);
  assert.equal(table.rows[1]![1], '"Lead" | staff');
});

test("a table is recognised while its rows are still streaming in", () => {
  const blocks = parseRich("| A | B |\n|---|---|\n| 1 | 2 |\n| 3");
  assert.ok(blocks[0]!.kind === "table" && blocks[0]!.rows.length === 2 && blocks[0]!.rows[1]![1] === "");
});

test("pipes inside code do not split a cell", () => {
  assert.deepEqual(splitRow("| `a | b` | c |"), ["`a | b`", "c"]);
});

test("fenced code keeps its language and survives being unterminated", () => {
  const [closed] = parseRich("```json\n{\"a\": 1}\n```");
  assert.ok(closed!.kind === "code" && closed!.lang === "json" && !closed!.open);
  const [open] = parseRich("```python\nprint(1)");
  assert.ok(open!.kind === "code" && open!.open && open!.text === "print(1)");
});

test("nested lists, checklists and rules", () => {
  const blocks = parseRich("- one\n  - nested\n- [x] done\n\n---\n1. first\n2. second");
  assert.ok(blocks[0]!.kind === "ul");
  assert.deepEqual((blocks[0] as { items: { depth: number; checked: boolean | null }[] }).items.map((i) => [i.depth, i.checked]), [[0, null], [1, null], [0, true]]);
  assert.deepEqual(blocks.slice(1).map((b) => b.kind), ["hr", "ol"]);
});

test("numbers are recognised with currency and unit suffixes", () => {
  assert.equal(toNumber("$120k"), 120000);
  assert.equal(toNumber("$95,000"), 95000);
  assert.equal(toNumber("12%"), 12);
  assert.equal(toNumber("n/a"), null);
});

test("numeric columns sort numerically with blanks last, text columns sort naturally", () => {
  const header = ["Name", "Pay"];
  const rows = [["b", "$95,000"], ["a", "n/a"], ["c", "$120k"], ["d", "$9k"]];
  assert.deepEqual(numericColumns(header, rows), [false, true]);
  assert.deepEqual(sortRows(rows, 1, "asc", true).map((r) => r[0]), ["d", "b", "c", "a"]);
  assert.deepEqual(sortRows(rows, 1, "desc", true).map((r) => r[0]), ["c", "b", "d", "a"]);
  assert.deepEqual(sortRows([["item 10"], ["item 2"]], 0, "asc", false).map((r) => r[0]), ["item 2", "item 10"]);
});

test("CSV quotes cells and keeps link addresses; markdown round-trips alignment", () => {
  const table = parseRich(TABLE)[1]!;
  assert.ok(table.kind === "table");
  const csv = toCSV(table.header, table.rows);
  assert.match(csv, /^Name,Role,Salary\nAcme \(https:\/\/acme\.io\),Next\.js dev,\$120k/);
  assert.ok(csv.includes('"Beta, Inc.","""Lead"" | staff"'));
  assert.match(toMarkdown(table.header, table.align, table.rows), /\| :--- \| :---: \| ---: \|/);
});
