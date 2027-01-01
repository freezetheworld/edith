---
name: selfedit
summary: Stage and apply owned-approved edits to EDITH's own code/UI as reviewable, reversible diffs.
tools: self_edit_propose, self_edit_apply
---
self_edit_propose renders the exact diff of a proposed change to EDITH's own source WITHOUT writing it, and returns a proposal id.
It is the safe way to change my own code/UI: nothing touches disk until you approve.
self_edit_apply writes an approved proposal to disk (risk=ACT, same approval gate as code_patch) using the same snapshot + atomic-write helpers, so code_undo can revert it.
Prefer this over raw code_patch when the change is to the agent's own backend or frontend, so you get to see the diff in the panel first.
