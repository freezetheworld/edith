# Rules for agents working here

## Write the document first

**No feature starts without its document.** Before writing any code for a feature, a fix that changes behaviour, or a
refactor, write (or extend) its document in `docs/` and commit it first:

- New work gets the next number: `docs/NN-short-title.md` (see `docs/README.md` for the highest), plus a line in the index
  `docs/README.md`. Work that continues an existing document adds a dated section to it instead.
- Say what the problem is (with the evidence: a chat number, a log line, a measurement), what will change and where (files,
  tools, settings, data), what is out of scope, and how it will be checked.
- Then build it. When it is done, update the same document with what was actually built, how it was checked, and what is
  still open. A change the document does not describe is not finished.

Small edits that change no behaviour (a typo, a comment, formatting) need no document.

## Tests

Too much testing is bad: every test is code someone has to maintain. Only add tests for the areas that need them:

- Safety and permission rules, such as what the agent may never do.
- Anything that can lose or corrupt data.
- A bug that really happened, so it stays fixed.
- Logic that is hard to check by hand.

Don't add tests for simple code, for every small variation of the same rule, or for things another test already covers. Prefer one test that proves the behaviour over many that repeat it. When a change works, show it working in the running app instead of adding a test for it.
