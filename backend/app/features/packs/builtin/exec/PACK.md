---
name: exec
summary: Run Python snippets for calculations and data work, and keep dev servers or long jobs running in the background.
tools: py_run, proc_start, proc_list, proc_read, proc_stop
---
py_run runs a short Python 3 program and returns what it prints; use it when code is clearer than many tool calls (parse a file, compute, transform data). It has no memory between runs. For anything that keeps running (a server, a watcher, a long build) use proc_start, then proc_read to see its output and proc_stop when finished. Do not leave processes running after the task. These need the owner's approval unless they chose YOLO.
