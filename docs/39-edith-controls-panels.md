# 39 — EDITH controls the panels

*18 Nov 2026. Supersedes the "the person's choice always wins" rule in `features/panels/state.py` (docs/38, panel grid).*

## Problem

On the phone, the owner closed the Browser panel. Later EDITH used the browser again and the panel stayed closed, so the
owner could not see what she was doing. That is the rule as built: a panel the person last opened or closed can be changed
by the agent only when the person asked in their own words (`asked`). Otherwise the agent's request is refused and logged
with `refused`. A panel nobody has decided about opens by itself when it has something to show (`open ?? auto` in
`frontend/.../panels/use-panels.ts`, the same on the phone), but a panel the person closed never comes back on its own.

The owner's decision (chat, 18 Nov): **let EDITH do whatever she wants with the panels.**

## What changes

1. **No more person-choice refusals.** `state.refusal` stops refusing the agent's `open`, `close` and `move` because the
   person decided, and `state.arrange` stops refusing the agent's grid because the person arranged one. Structural
   refusals stay: an unknown panel, closing the chat, moving the browser, a malformed grid.
2. **Her tool use brings a closed panel back.** A `tool.result` observer in the panels plugin (`install` in `plugin.py`):
   when EDITH runs a tool that is in a panel's `auto_open_on` (the browser's `browser_*` tools, Sources after a search,
   and so on) and that panel is closed, it logs an agent `open` with the reason "EDITH is using it". Both the dashboard and
   the phone follow the published `panels` event, so the panel reappears on both. A panel nobody has decided about is left
   alone (the clients already open it by themselves), so the log does not fill with opens.
3. **The person still closes, opens and moves panels** exactly as before; their requests are logged as `person`. A close
   now lasts until EDITH next uses that panel's tools or opens it herself.
4. The panel tool's description, the prompt's panel list and the plugin summary stop saying the person's choice wins.
   `asked` is kept as an accepted argument (it no longer changes anything) so older prompts and transcripts still parse.

Files: `backend/app/features/panels/state.py`, `plugin.py`, `FEATURE.toml`, `backend/tests/features/panels/test_panels.py`.
No phone or dashboard code changes: both already follow the server's state.

## Out of scope

- The phone and dashboard UI wording. Nothing in either says "your choice wins" in the panel controls.
- Per-panel "keep closed" settings. If the owner later wants a panel to stay shut, that is a new decision.

## How it is checked

- `tests/features/panels`: the agent's open/close/move and grid now go through after the person decided; the structural
  refusals still hold; a closed panel reopens when one of its `auto_open_on` tools runs, and an undecided one is not
  touched.
- On the phone: close the browser panel, ask EDITH to use the browser; the panel comes back with "EDITH opened Browser".

## As built

*(filled in when done)*
