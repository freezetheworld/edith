import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentMessage } from "../src/lib/agent.ts";
import { codeChangesOf, commonFolder, diffStats, sinceTurn } from "../src/lib/code-changes.ts";
import type { Member } from "../src/lib/crew-scope.ts";

const main: Member = { key: "main", chat: 1, name: "Main", emoji: "✦", dot: "", ring: "", running: false, main: true };
const worker: Member = { key: "c2", chat: 2, name: "Worker", emoji: "🤖", dot: "", ring: "", running: false };

function tool(id: number, chat: number, name: string, path: string, diff: string, content: string, at: string, status: "ok" | "denied" = "ok"): AgentMessage {
  return { id, kind: "tool", content, data: { name, status, args: { path }, diff }, created_at: at };
}

test("counts added and removed lines without the file headers", () => {
  assert.deepEqual(diffStats("--- a.py\n+++ a.py\n@@\n-old\n+new\n+more\n"), { additions: 2, removals: 1 });
});

test("one entry per file, newest first, with the latest diff and every edit counted", () => {
  const messages = [
    tool(1, 1, "code_write", "/w/a.py", "--- a.py\n+++ a.py\n+hello\n", "Created a.py (1 lines).", "2026-01-01T00:00:01Z"),
    tool(2, 1, "code_patch", "/w/a.py", "--- a.py\n+++ a.py\n-hello\n+bye\n+more\n", "Edited a.py (+2 −1)", "2026-01-01T00:00:02Z"),
    tool(3, 1, "code_patch", "/w/b.py", "--- b.py\n+++ b.py\n+x\n", "Edited b.py (+1 −0)", "2026-01-01T00:00:03Z"),
    tool(4, 1, "code_patch", "/w/b.py", "ignored", "Edited b.py", "2026-01-01T00:00:04Z", "denied"),
  ];
  const changes = codeChangesOf([main], (chat) => (chat === 1 ? messages : undefined));
  assert.deepEqual(changes.map((c) => c.path), ["/w/b.py", "/w/a.py"]);
  const a = changes.find((c) => c.path === "/w/a.py")!;
  assert.equal(a.kind, "modified"); // the later patch wins over the create
  assert.equal(a.edits, 2);
  assert.equal(a.additions, 2);
  assert.equal(a.removals, 1);
  const b = changes.find((c) => c.path === "/w/b.py")!;
  assert.equal(b.edits, 1); // a denied call changed nothing, so it is not counted
  assert.equal(b.kind, "modified");
});

test("an undo becomes the file's latest state and shows who did it", () => {
  const messages = [
    tool(1, 2, "code_patch", "/w/a.py", "--- a.py\n+++ a.py\n-old\n+new\n", "Edited a.py (+1 −1)", "2026-01-01T00:00:01Z"),
    tool(2, 2, "code_undo", "/w/a.py", "--- a.py\n+++ a.py\n-new\n+old\n", "Undid the last change to /w/a.py.", "2026-01-01T00:00:02Z"),
  ];
  const changes = codeChangesOf([main, worker], (chat) => (chat === 2 ? messages : undefined));
  assert.equal(changes[0]!.kind, "undone");
  assert.equal(changes[0]!.member.key, "c2");
  assert.equal(changes[0]!.edits, 2);
});

test("paths share their common folder when there is a useful one", () => {
  assert.equal(commonFolder(["/home/u/proj/app/a.py", "/home/u/proj/app/b.py"]), "/home/u/proj/app/");
  assert.equal(commonFolder(["/home/u/a.py"]), "");
  assert.equal(commonFolder(["/one/a.py", "/two/b.py"]), "");
});

test("a new user message resets the Changes panel to that turn", () => {
  const changes = codeChangesOf(
    [main],
    () => [
      tool(10, 1, "code_patch", "/w/a.py", "+a\n", "Edited a.py", "2026-01-01T00:00:01Z"),
      tool(20, 1, "code_patch", "/w/b.py", "+b\n", "Edited b.py", "2026-01-01T00:00:02Z"),
    ],
  );
  assert.deepEqual(sinceTurn(changes, 15).map((c) => c.path), ["/w/b.py"]);
  assert.deepEqual(sinceTurn(changes, 0).map((c) => c.path), ["/w/b.py", "/w/a.py"]);
});

test("a self_edit_apply is tracked by its result path", () => {
  const message = tool(30, 1, "self_edit_apply", "", "+new\n", "Applied +1 −0", "2026-01-01T00:00:03Z");
  (message.data as { path?: string }).path = "/w/self.py";
  const changes = codeChangesOf([main], () => [message]);
  assert.deepEqual(changes.map((c) => c.path), ["/w/self.py"]);
});
