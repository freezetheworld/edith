import assert from "node:assert/strict";
import { test } from "node:test";
import { cells, columnCount, columnsFor, dropPanel, fitColumns, nudge, resplit } from "../src/app/(app)/agent/panels/grid.ts";
import { GAP, MAX_PANELS, MIN_CHAT, MIN_PANEL, MIN_STAGE, planLayout, shownPanels } from "../src/app/(app)/agent/panels/fit.ts";

// Widths measured on the real dashboard: with Sources, Tools, Agents and the browser all open, the chat was 0px at
// 1100 and 1400 and 46px at 1800. These numbers are the room (px) the chat card and browser column share.
const ROOMS = { w1100: 772, w1400: 1072, w1800: 1472, w2560: 2232 };

test("the chat never gets less than its minimum width, whatever is open", () => {
  for (const mode of ["closed", "docked", "expanded"] as const) {
    for (const room of [700, 772, 900, 1072, 1472, 2232, 3000]) {
      const l = planLayout(room, true, mode);
      const stage = l.stacked ? 0 : mode === "closed" ? 0 : l.stagePx ?? MIN_STAGE;
      const panels = l.maxPanels * MIN_PANEL;
      const gap = mode === "closed" || l.stacked ? 0 : GAP;
      assert.ok(room - stage - gap - panels >= l.chatMinPx, `${mode} @${room}: chat gets ${room - stage - gap - panels}, needs ${l.chatMinPx}`);
    }
  }
});

test("the browser drops below the chat when beside it would squeeze the chat", () => {
  assert.equal(planLayout(ROOMS.w1100, true, "docked").stacked, true);
  assert.equal(planLayout(ROOMS.w1400, true, "docked").stacked, false);
  assert.equal(planLayout(ROOMS.w1100, true, "closed").stacked, false);
});

test("a wide window shows every panel beside a docked browser (stacked in pairs); a narrow one fits fewer", () => {
  assert.ok(planLayout(ROOMS.w2560, true, "docked").maxPanels * 2 >= MAX_PANELS);
  assert.ok(planLayout(ROOMS.w1400, true, "docked").maxPanels < MAX_PANELS);
  assert.equal(planLayout(ROOMS.w1100, true, "docked").maxPanels, 1); // stacked: the browser is below, so the card has the row to itself
});

test("a panel you open is never left with no room just because the browser is docked", () => {
  for (const room of [ROOMS.w1400, ROOMS.w1800, ROOMS.w2560]) {
    for (const wanted of [1, 2, 3]) {
      const l = planLayout(room, true, "docked", wanted);
      assert.ok(l.maxPanels >= 1, `@${room} wanting ${wanted}: no panel fits`);
    }
  }
  // it takes the room from the browser, never below the browser's own minimum
  assert.equal(planLayout(ROOMS.w1400, true, "docked", 3).stagePx, MIN_STAGE);
  // and with nothing open the browser keeps its usual 44%
  assert.equal(planLayout(ROOMS.w1800, true, "docked", 0).stagePx, Math.round(ROOMS.w1800 * 0.44));
});

test("panel widths share what is left and stay within 16rem and the panel's own wide size", () => {
  const l = planLayout(ROOMS.w2560, true, "closed");
  assert.equal(l.panelRem(1, 24), 24);
  const three = l.panelRem(3, 24);
  assert.ok(three >= 16 && three <= 24);
  const tight = planLayout(ROOMS.w1400, true, "docked");
  assert.ok(tight.panelRem(2, 22) >= 16);
});

test("below the side-by-side breakpoint nothing is constrained (the panels are hidden by CSS there)", () => {
  const l = planLayout(600, false, "docked");
  assert.equal(l.chatMinPx, 0);
  assert.equal(l.stagePx, null);
  assert.equal(l.stacked, false);
});

test("the panels that were opened longest ago give way first", () => {
  const panels = [
    { id: "sources", open: true, at: 0 }, // opened by itself
    { id: "tools", open: true, at: 0 },
    { id: "agents", open: true, at: 5000 }, // you just opened it
  ];
  assert.deepEqual([...shownPanels(panels, 2)].sort(), ["agents", "sources"]); // tie on `at` keeps list order
  assert.deepEqual([...shownPanels(panels, 1)], ["agents"]);
  assert.deepEqual([...shownPanels(panels, 0)], []);
  assert.deepEqual([...shownPanels(panels.map((p) => ({ ...p, open: p.id === "tools" })), 3)], ["tools"]);
});

test("the minimum is large enough to read", () => {
  assert.ok(MIN_CHAT >= 28 * 16);
});

test("an agent's panel never pushes out one the person opened", () => {
  const panels = [
    { id: "sources", open: true, at: 1, person: true },
    { id: "tools", open: true, at: 9, person: false },
  ];
  assert.deepEqual([...shownPanels(panels, 1)], ["sources"]);
});

test("three panels beside a docked browser on a 2560px screen stack in two readable columns instead of three cramped ones", () => {
  // the real case: Tools, Terminals and Sources at 16rem each, text cut off, the chat at its minimum
  const l = planLayout(ROOMS.w2560, true, "docked", 3);
  const cols = fitColumns(columnsFor(["tools", "terminals", "chat", "sources"], new Set(["chat", "tools", "terminals", "sources"]), null), columnCount(3, l.avail));
  assert.deepEqual(cols, [["tools", "terminals"], ["chat"], ["sources"]]);
  assert.ok(l.panelRem(2, 24) >= 20, `columns get ${l.panelRem(2, 24)}rem`);
  // with room for every panel on its own they stay side by side
  assert.equal(columnCount(2, 5000), 2);
});

test("dropping a panel: on an edge it becomes a column beside, on a half it joins the stack; the chat stays alone", () => {
  const cols = [["chat"], ["tools"], ["sources"]];
  assert.deepEqual(dropPanel(cols, "sources", "tools", "bottom"), [["chat"], ["tools", "sources"]]);
  assert.deepEqual(dropPanel(cols, "sources", "chat", "top"), [["sources"], ["chat"], ["tools"]]); // beside, never in the chat's column
  assert.deepEqual(dropPanel([["chat"], ["tools", "sources"]], "sources", "tools", "right"), [["chat"], ["tools"], ["sources"]]);
  assert.deepEqual(nudge([["chat"], ["tools", "sources"]], "sources", "up"), [["chat"], ["sources", "tools"]]);
});

test("resizing a split between stacked panels moves only that split and keeps both readable", () => {
  const stack = ["a", "b", "c"];
  const w = resplit({}, stack, "a", "b", 100, 900); // a column 900px tall, a third each, split moved down 100px
  const at = cells([stack], w);
  assert.equal(Math.round((at.a!.height / 100) * 900), 400);
  assert.equal(Math.round((at.c!.height / 100) * 900), 300); // the third panel is untouched
  const squeezed = cells([stack], resplit({}, stack, "a", "b", 9000, 900));
  assert.equal(Math.round((squeezed.b!.height / 100) * 900), 120); // never below the minimum
});

test("the chat is always shown, however little room there is", () => {
  const panels = [
    { id: "chat", open: false, at: 0 },
    { id: "sources", open: true, at: 9 },
  ];
  assert.deepEqual([...shownPanels(panels, 0, new Set(["chat"]))], ["chat"]);
  assert.deepEqual([...shownPanels(panels, 1, new Set(["chat"]))].sort(), ["chat", "sources"]);
});
