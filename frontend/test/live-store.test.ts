import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentMessage } from "../src/lib/agent.ts";
import { EMPTY, evictable, mergeSnapshot, reduce, shownContent, type State } from "../src/lib/live-store.ts";

const msg = (id: number, content = "", data: Partial<AgentMessage["data"]> = {}): AgentMessage => ({ id, kind: "assistant", content, data: data as AgentMessage["data"], created_at: "" });

test("words streamed before a chat is opened are not lost, and the final message replaces them", () => {
  // The answer starts streaming while nobody has the chat open; the server keeps the streaming row empty until it is done.
  let s: State = reduce(EMPTY, { type: "delta", id: 7, messageId: 70, text: "Hel" });
  s = reduce(s, { type: "messages", id: 7, list: [msg(70, "", { streaming: true })], more: false }); // opened mid-answer
  s = reduce(s, { type: "delta", id: 7, messageId: 70, text: "lo" });
  const shown = s.messages[7]!.map((m) => shownContent(m, s.stream));
  assert.deepEqual(shown, ["Hello"]);
  const listBefore = s.messages[7];
  s = reduce(s, { type: "delta", id: 7, messageId: 70, text: "!" });
  assert.equal(s.messages[7], listBefore, "a streamed word must not change the message list (that is what re-rendered the whole chat)");
  s = reduce(s, { type: "message", id: 7, message: msg(70, "Hello!") });
  assert.equal(shownContent(s.messages[7]![0]!, s.stream), "Hello!");
  assert.equal(s.stream[70], undefined);
});

test("a re-read page keeps earlier pages and newer messages instead of replacing the list", () => {
  const have = [msg(1), msg(2), msg(3), msg(4), msg(5)]; // 1-2 came from "Load earlier"; 5 arrived on the stream
  const page = [msg(3, "fresh"), msg(4)];
  assert.deepEqual(mergeSnapshot(have, page).map((m) => [m.id, m.content]), [[1, ""], [2, ""], [3, "fresh"], [4, ""], [5, ""]]);
  let s = reduce(EMPTY, { type: "messages", id: 1, list: [msg(3), msg(4)], more: true });
  s = reduce(s, { type: "messages", id: 1, list: [msg(1), msg(2)], more: false, prepend: true });
  s = reduce(s, { type: "messages", id: 1, list: [msg(3), msg(4)], more: true }); // reconnect re-reads the newest page
  assert.deepEqual(s.messages[1]!.map((m) => m.id), [1, 2, 3, 4]);
  assert.equal(s.more[1], false, "the oldest page held decides whether there is more to load");
});

test("only chats off screen are evicted, oldest first", () => {
  assert.deepEqual(evictable([1, 2, 3, 4], 2, new Set([1])), [2, 3]);
  assert.deepEqual(evictable([1, 2], 5, new Set()), []);
});
