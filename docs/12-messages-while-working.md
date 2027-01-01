# Messages while the agent works (the mailbox)

You can write while the agent is mid-turn. The message is stored at once (shown as a dashed bubble) but is not part of the agent's log until it is **delivered** at a safe moment.

## Why not just append it

Providers require an assistant tool call to be followed directly by its tool results. A user row spliced into the middle of a tool batch breaks the next request. So a mid-turn message is held (`state: "pending"`, ignored by `SqlStore.sync` via `HELD`) and delivered at the tail.

## Lanes

| Lane | Keys | Delivered | How |
|---|---|---|---|
| steer (default) | Enter | before the next model call | `inbox` extension on `step.start` |
| queue | Alt+Enter | when the turn would finish; the turn goes on instead (`Continue("")`) | `inbox` on `turn.end` |
| redirect | Ctrl/Cmd+Enter, or "Now" on the bubble | immediately: the running step is cancelled, then the chat runs again | `runner.cut` |

Words that arrive as a turn ends, stops or waits for an answer are caught by `runner._finish`: stopped turns only record them (no auto-run), others run again.

## The model's view

Delivered mid-turn rows carry `frame` (steer or redirect), `during` (the tool in flight) and `waited` seconds. `core/messages._framed` tells the model the message is new input from the user, not tool output, so it folds it in instead of dropping the task. The dashboard shows the raw text.

## Pieces

- `core/loop.py`: ephemeral `step.start` before each model call; `Continue("")` = another round, input already logged.
- `agent/adapters/mailbox.py`: `pending`, `deliver`. `features/inbox/plugin.py`: the subscribers and the in-flight tool.
- `api/agent.py`: `POST …/messages` stores a pending row while running (slash commands still get 409); `PATCH …/messages/{id}` changes the lane, the text, or withdraws it (only while pending).
- Tests: `tests/features/inbox/test_mailbox.py`. Live checked: a steer sent during `sleep 20` reached the model after the tool result; a redirect during `sleep 120` took 2 s.

## Talking to the crew

While a crew member is working, `@Name your words` (or `@crew` for everyone working) goes into that member's own mailbox (steer lane) instead of the parent's. Typing `@` in the composer lists who is working. The parent keeps one bubble ("Went to Worker") and the parent model is told about it (`frame: "routed"`) so it is not confused by the member's changed work. If the member finishes before reading, the message is taken back and the parent gets a notice. A name that matches nobody running falls through to the parent. Redirect (cut in now) is not available for crew members: their step is part of the parent's delegate call.

Live checked: `@worker also end your reply with MANGO` sent during the worker's `sleep 30` was read at its next step and the answer ended with MANGO.

Not built yet: keeping the cut step's partial reply in the model's context after a redirect.
