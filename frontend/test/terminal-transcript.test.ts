import assert from "node:assert/strict";
import { test } from "node:test";
import { transcript } from "../src/app/(app)/agent/panels/transcript.ts";

const run = { id: "a", session_id: 1, shell: "This computer", command: "ls", user: "me", host: "my-pc", cwd: "~/Desktop/project", at: 0, output: "", running: true, exit: null, note: "", ms: null, skipped: false };

test("the screen only grows as a command runs, ends and the next one starts, so nothing has to be redrawn", () => {
  const screens = [
    transcript([run]),
    transcript([{ ...run, output: "a\n" }]),
    transcript([{ ...run, output: "a\nb" }]),
    transcript([{ ...run, output: "a\nb", running: false, exit: 3 }]),
    transcript([{ ...run, output: "a\nb", running: false, exit: 3 }, { ...run, id: "b", command: "pwd" }]),
  ];
  for (let i = 1; i < screens.length; i++) assert.ok(screens[i]!.startsWith(screens[i - 1]!), `step ${i}`);
  assert.ok(screens[3]!.includes("[exit 3]"));
});

test("the prompt is the real user, host and working directory, not a decorative edith@local", () => {
  const screen = transcript([run]);
  assert.ok(screen.includes("me@my-pc"));
  assert.ok(screen.includes("~/Desktop/project"));
  assert.ok(!screen.includes("edith@local"));
});
