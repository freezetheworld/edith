---
name: author
summary: Write yourself new capability packs (workflows, playbooks, small scripts) into the vault.
tools: pack_write, pack_remove
---
When you solve something you will probably meet again, save it: pack_write with a clear one-line summary (that line is all you will see next time until you unlock it), notes saying when and how to use it, and, if code is the point, small scripts (python, shell or node). Scripts get their input as JSON in $PACK_INPUT and print their result. Keep scripts short and boring; the owner approves each run. Prefer regrouping existing tools and writing notes over scripts. Check use('...') lists before duplicating a pack.
