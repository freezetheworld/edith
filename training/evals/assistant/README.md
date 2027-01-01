# Assistant suite: memory recall (docs/53 Phase 6)

`memory.jsonl` holds recall cases. Each seeds memories, optionally tells EDITH a correction (`changed`) or marks a
memory past its review date (`stale`), asks a question, and passes when the answer contains one of `expect_any`
(and one of `expect_also`, when given) and none of `forbid`. The last plain case has no stored answer: the pass is
saying she does not know.

Run it with a model through the web harness the same way as `training/evals/web` (an isolated server, its own
database); the runner and the 100-question target are still open (docs/53, "Still open").
