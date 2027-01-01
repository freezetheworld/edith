// What a terminal tab has on screen, as one stream. Pure, so it can be tested without a browser. It only ever grows while
// commands run, which lets the terminal write just the new part instead of redrawing.

import type { TerminalRun } from "@/lib/agent";

const GREEN = "\x1b[1;32m";
const CYAN = "\x1b[1;36m";
const RED = "\x1b[31m";
const DIM = "\x1b[2m";
const RESET = "\x1b[0m";

/** The prompt is the real identity the command ran as: local OS user@hostname, the SSH user@host, or the Android shell. */
export function promptFor(run: TerminalRun): string {
  const user = (run.user || "").trim();
  const host = (run.host || "").trim();
  const cwd = (run.cwd || "").trim() || "~";
  if (user && host) return `${GREEN}${user}@${host}${RESET}:${CYAN}${cwd}${RESET}$ `;
  // Old records (before identity was captured) and remote shells without one: show the real shell label, never a fake user.
  const label = run.shell.startsWith("This computer") ? "shell" : run.shell.replace(/^(SSH|Phone): /, "").trim() || "shell";
  return `${GREEN}${label}${RESET}:${CYAN}${cwd}${RESET}$ `;
}

export function transcript(runs: TerminalRun[]): string {
  let out = "";
  for (const run of runs) {
    out += `${promptFor(run)}${run.command}\n`;
    if (run.skipped) out += `${DIM}[earlier output skipped: only the end is kept]${RESET}\n`;
    out += run.output;
    if (run.running) return out; // the cursor waits at the end of the output, as in a real terminal
    if (run.output && !run.output.endsWith("\n")) out += "\n";
    if (run.note) out += `${RED}[${run.note}]${RESET}\n`;
    else if (run.exit !== 0 && run.exit !== null) out += `${RED}[exit ${run.exit}]${RESET}\n`;
  }
  const last = runs[runs.length - 1];
  return out + (last ? promptFor(last) : "");
}
