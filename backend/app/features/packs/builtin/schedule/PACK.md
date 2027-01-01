---
name: schedule
summary: The way to do anything later, on a timer, or while the owner is away: runs a prompt at a time or on a repeat, each run in a new chat (watches, reminders, daily checks).
tools: schedule_add, schedule_list, schedule_remove, schedule_pause, schedule_resume
---
schedule_add starts a new chat with your prompt at the given time ('in 2h', 'in 1m' or an ISO time like 2026-11-04T09:00), optionally repeating (every='1m', '1h', '1d'). This is how work survives the owner leaving: never start background daemons, cron jobs or detached scripts for it.
The prompt must stand alone, as steps with your own tools (open this page in your browser, read X, write the note Y), not a script to run. Say what to report.
Every run is YOLO: it acts without asking, since nobody is there to approve. Write the prompt so it only does what the owner asked.
A watch that should stop itself: make it repeating, and write in its prompt "when <condition>, do <action>, then remove this job with schedule_remove (find it with schedule_list)". A job that should run N times: say so in the prompt and have the last run remove the job.
Use schedule_list before adding a duplicate, and tell the owner what you scheduled.
Active hours: a repeating job that should only act at some times of day gets hours='08:55-21:45' (owner's time zone). Outside them no run starts, so the prompt needs no time check and nothing is logged for skipped slots.
A repeating job the owner set up in another chat is theirs: never cancel it to get it out of the way. If you need the browser (or anything it uses) for a while, schedule_pause it and schedule_resume it when you are done, and say so in your reply.
