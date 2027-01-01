import assert from "node:assert/strict";
import { test } from "node:test";
import { pickChat } from "../src/app/(app)/agent/sessions/pick-chat.ts";

const none = new Set<number>();
const chats = [{ id: 283, parent_id: 282 }, { id: 277, parent_id: null }];

test("a chat that no longer exists opens a new chat, never another chat", () => {
  assert.deepEqual(pickChat(343, none, chats, true), { active: "new", gone: true });
  assert.deepEqual(pickChat(343, none, [], false), { active: "new", gone: false }); // the list has not loaded yet
});

test("with nothing picked it opens your latest own chat, not a crew chat", () => {
  assert.deepEqual(pickChat(null, none, chats, true), { active: 277, gone: false });
});
