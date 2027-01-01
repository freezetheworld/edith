---
name: code
summary: List, read, search, edit, diff, undo and test code in the workspace, with edits that refuse to break Python/JSON.
tools: code_list, code_read, code_search, code_patch, code_write, code_diff, code_undo, code_run
---
How to work on code:
1. Orient: code_list the project (it shows files and line counts), read its AGENTS.md / CLAUDE.md / README if there is one, and look at how its tests run.
2. Find: code_search for the symbols involved, then read every file you need in ONE code_read call: paths with full paths as code_list shows them, or path=<project folder> plus paths relative to it (up to 8; outline=true for a map of big files). Read the tests that cover the code too. Results stay in your context: do not read the same file again unless it changed.
3. Change: code_patch. The most reliable edit is {"op": "replace", "old": "<exact text copied from code_read, without the line-number column>", "new": "..."}. Other anchors: {"symbol": "Class.method", "new": "..."} replaces a whole definition INCLUDING its signature line; add "part": "body" to keep the signature; {"lines": [12, 20], "expect": "<what line 12 holds>", "op": "delete"}; {"text": "a unique line", "op": "insert_after", "new": "..."} — for insert_before/insert_after give only the NEW lines, never the anchor line again. Several edits in one call apply together or not at all; a unified diff ("diff") also works. Keep diffs minimal and leave unrelated code alone.
4. Prove: run the project's own tests or linter (it uses the project's .venv when there is one) and fix what they report. Save steps: give code_patch / code_write a then_run with the test command, so the edit and its check are ONE call; to run several checks, put them in one code_run separated by ; . Reproduce a bug first when you can.
5. Report: what changed (files), and the check result.

Rules the tools enforce: you must have read a file in this chat before changing it (re-read after anything else touched it); edits that would stop Python/JSON parsing are refused with the reason, so fix the edit instead of forcing it; code_run refuses commands that only look around (use code_list / code_search / code_read) and commands that write files (use code_patch / code_write so the change is tracked and undoable). If a call is refused, read the reason, do what it says once, and do not repeat the same call. code_write is for new files; code_diff shows your changes to a file; code_undo reverts your last one.
