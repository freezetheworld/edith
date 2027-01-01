# Grown EDITH: what she looks like in her fullest form

Written 2026-11-07. This is a vision, not a status report: most of it is not built. The "Today" column in section 2 is the only part describing what exists.

**In her fullest form, EDITH stops being a chat you open and becomes a continuous presence across your machines, with memory, and with authority you can see and revoke.** Big labs can't easily match that, because it depends on your devices, your history and your trust.

## 1. A day with full EDITH

- **Morning:** the notch says, "A dependency broke your deploy overnight. I found the cause and prepared a fix in a copy of the repo. Want to see the result?" You approve the outcome, not a command.
- **At your desk:** you talk or type, and work moves between PC, phone and servers with no restart. Her browser, terminals and crew are there when you want to watch, and out of the way when you don't.
- **Away from your desk:** you ask from your phone, and she picks up the same task with the same context.
- **When she's unsure:** she asks once, at a good moment, and keeps going on what's safe meanwhile.
- **When she's wrong:** you scrub back to the mistake, correct it, and she reruns from there and remembers the lesson.
- **Night:** she reviews her own failures, proposes improvements to herself with evidence, and leaves them for your approval.

## 2. What that takes

| Capability | Today | Fullest form |
|---|---|---|
| **Presence** | Chat, notch, voice, schedules | Watches what you allow, and starts useful work unprompted |
| **Reach** | Browser, shell, SSH, phone, Whonix, camera, TV | One body across all of them, with tasks moving between devices |
| **Memory** | Memories, vault, chat history | Understands your projects, people and habits, and can show why it believes something |
| **Judgment** | Goals, crew, critic, verification | Plans for days, knows when it's out of its depth, and says so |
| **Trust** | Three modes, approvals, taint, fail-closed policy | Earned permissions, provenance on all data, undo, and every claim backed by evidence |
| **Growth** | Plugins, packs, agent-written packs | Builds its own tools and interfaces, and improves itself only with proof |

## 3. What the kernel becomes

Today it manages plugins. In full EDITH, it's closer to an operating system for one agent:

- **Permanent log:** one history across every device, and the source of truth for everything else.
- **Forkable world:** try things safely, compare results, and roll back.
- **Authority:** the kernel enforces who may do what, instead of trusting the model.
- **Attention:** your time is treated as the scarcest resource, so interruptions must be worth it.

## 4. Hard limits

- **Models still make mistakes:** the design has to contain them, because it can't remove them.
- **Some actions can't be undone:** a sent message or a payment stays gated, however advanced she gets.
- **Proactive agents are expensive and can get annoying:** a background agent that interrupts badly gets switched off.
- **Reach raises the stakes:** an agent with your phone, servers and sign-ins is a serious target, so trust has to grow before autonomy does.
- **This is years of work:** one person can get far, but not all of it at once.

## 5. Build order

Each step is useful alone and makes the next one possible:

1. **Trust foundation:** provenance on all data, and declared effects for every tool. It closes the taint gap and everything else depends on it. The gap: taint only triggers on text the scanner flags, so in YOLO mode an attack the scanner misses isn't stopped (see `10-prompt-injection.md`).
2. **Forkable world:** this enables approving outcomes, editing the past and safe experiments.
3. **Continuity:** one task and one memory across PC, phone and servers.
4. **Proactivity:** she can safely start work once the first three exist.
5. **Self-improvement:** this comes last, because it's only safe with replay and proof.

**Before step 1:** finish the current list (benchmark, reboot check and the notch's CPU spin), because this can't be built on a shaky base.

## 6. Open-source note

GitHub's trending lists on 2026-11-07 favoured add-ons for existing harnesses over new harnesses, so EDITH doesn't need public validation to be worth building. Build her as your own system, and later release whichever pieces others want. Check prior art before calling any piece new: the two ideas searched so far, compiling repeated work and checking an agent's claims against its log, both already exist as projects.

## 7. Open decision

Which moment should work first? It decides where step 1 points.

- The overnight fix waiting in the morning **(recommended: it needs trust, forking and proactivity together, so it pulls the right foundations into place)**
- Scrubbing back to correct a mistake
- Moving a task from PC to phone
