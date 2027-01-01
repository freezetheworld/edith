import type { AgentMessage } from "@/lib/agent";
import type { Member } from "@/lib/crew-scope";

/** The tools that change a file. A denied call changed nothing, so it is not listed. */
export const CODE_CHANGE_TOOLS = new Set(["code_patch", "code_write", "code_undo", "self_edit_apply"]);

export type CodeChangeKind = "created" | "modified" | "undone";

/** One file the chat (or one of its agents) changed: the latest diff, who did it, and how many calls touched it. */
export type CodeChange = {
  path: string;
  kind: CodeChangeKind;
  diff: string;
  additions: number;
  removals: number;
  edits: number;
  at: string;
  messageId: number;
  member: Member;
};

/** What `GET /agent/sessions/{id}/changes` returns: the same entry, attributed by chat instead of by member. */
export type CodeChangeDto = Omit<CodeChange, "member" | "messageId"> & { message_id: number; session_id: number };

/** Added and removed lines in a unified diff, not counting the `+++`/`---` file headers. */
export function diffStats(text: string): { additions: number; removals: number } {
  let additions = 0;
  let removals = 0;
  for (const line of text.split("\n")) {
    if (line.startsWith("+") && !line.startsWith("+++")) additions += 1;
    else if (line.startsWith("-") && !line.startsWith("---")) removals += 1;
  }
  return { additions, removals };
}

function kindOf(message: AgentMessage): CodeChangeKind {
  if (message.data.name === "code_undo") return "undone";
  if (message.data.name === "code_write" && message.content.startsWith("Created")) return "created";
  return "modified";
}

/** Every changed file, once, newest change first. The latest edit's diff is the one shown; edits counts every call. */
export function codeChangesOf(members: Member[], messagesOf: (id: number) => AgentMessage[] | undefined): CodeChange[] {
  const counts = new Map<string, number>();
  const latest = new Map<string, CodeChange>();
  for (const member of members) {
    for (const message of messagesOf(member.chat) ?? []) {
      if (message.kind !== "tool" || !CODE_CHANGE_TOOLS.has(message.data.name ?? "")) continue;
      if (message.data.status && message.data.status !== "ok") continue; // a denied or failed call changed nothing
      const path = message.data.path ?? (typeof message.data.args?.path === "string" ? message.data.args.path : "");
      if (!path) continue;
      counts.set(path, (counts.get(path) ?? 0) + 1);
      const have = latest.get(path);
      if (have && have.at > message.created_at) continue; // members are read separately; the newest call wins
      const diff = message.data.diff ?? "";
      const { additions, removals } = diffStats(diff);
      latest.set(path, {
        path,
        kind: kindOf(message),
        diff,
        additions,
        removals,
        edits: counts.get(path) ?? 1,
        at: message.created_at,
        messageId: message.id,
        member,
      });
    }
  }
  return [...latest.values()].sort((a, b) => b.at.localeCompare(a.at)).map((c) => ({ ...c, edits: counts.get(c.path) ?? c.edits }));
}

/** The changes made since a user message: the current turn's work. A new user message moves the line and resets the view. */
export function sinceTurn(changes: CodeChange[], turnStartId: number): CodeChange[] {
  return changes.filter((change) => change.messageId > turnStartId);
}

/** The longest common folder, so a panel can show `app/agent/runner.py` instead of the whole home path. */
export function commonFolder(paths: string[]): string {
  if (paths.length < 2) return "";
  const parts = paths.map((p) => p.split("/"));
  const first = parts[0]!;
  let i = 0;
  while (i < first.length - 1 && parts.every((p) => p[i] === first[i])) i += 1;
  const joined = first.slice(0, i).join("/");
  return !joined || joined === "/" ? "" : `${joined}/`;
}
