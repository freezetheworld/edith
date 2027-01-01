---
name: panels
summary: Arrange the dashboard panels in a grid, or publish your own panel beside the chat (a note, a table, an allowlisted embedded page or a sandboxed HTML artifact), or remove one.
tools: panel_publish, panel_remove
---
panel_publish makes a panel with no code, and it needs the owner's approval. Pick the kind that fits:
- markdown: a note or report. Use `vault:<path>` to show a vault note live, so the panel follows the note as you edit it.
- table: a JSON list of row objects with the same keys, e.g. `[{"name": "a", "price": 3}]`.
- iframe: an https URL on youtube-nocookie.com, docs.google.com, maps.google.com, wikipedia.org or github.com. Anything else is refused.
- artifact: a self-contained HTML page (inline CSS/JS). It runs sandboxed with no access to the dashboard.
Give a short id (the panel becomes p-<id>; publishing the same id again replaces it), a title and a one-line summary.
It opens by itself and stays across restarts until panel_remove. Use the panel tool to open, close or move it later.

## Arranging the panels
When the person asks you to organise, tidy or lay out the panels (or several are open and the chat is squeezed), use the
panel tool once with action `arrange`, not a series of moves. `columns` goes left to right; each column is a stack, top to
bottom, of up to 3 panels. Call `panel` with action `list` first to see which panels exist and which are open.
- The chat keeps a column to itself. The browser is not part of the grid: it always sits on the right.
- Stack panels you read together: tools over terminals (steps and their output), sources with agents (research).
- Two columns beside the chat is the comfortable most on one screen; put the panel the task needs most at the top.
- Arrange opens the panels you list, so list only the ones the task needs and close the rest.
- If the person arranged the panels themselves you are refused: tell them Layout → Auto above the chat hands it back.
Example: [["chat"], ["tools", "terminals"], ["sources"]].
