"""selfedit: staged, owner-approved edits to EDITH's own source (backend or frontend).

A proposal computes the exact diff of a change against the file on disk WITHOUT
writing it. It is stored per session and only applied when the owner approves
through the frontend panel (or the apply tool, which itself requires approval).
Reuses the code feature's codekit for all path-guarding, edit resolution,
syntax checks and diff rendering, so self_edit can never bypass the workspace
or secrets protections that code_patch already enforces.
"""
