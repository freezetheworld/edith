// Which chat the screen shows. Pure, so it can be tested without a browser.

type Chat = { id: number; parent_id: number | null; job_id?: number | null };

/**
 * A chat that was picked but no longer exists is `gone` and shows a new chat, never another one. With nothing picked it is the
 * latest of your own chats: a crew chat or a scheduled run is only ever opened on purpose.
 */
export function pickChat(selected: number | "new" | null, fresh: ReadonlySet<number>, sessions: readonly Chat[], loaded: boolean): { active: number | "new"; gone: boolean } {
  if (selected === "new") return { active: "new", gone: false };
  if (typeof selected === "number") {
    if (fresh.has(selected) || sessions.some((s) => s.id === selected)) return { active: selected, gone: false };
    return { active: "new", gone: loaded };
  }
  return { active: sessions.find((s) => s.parent_id === null && s.job_id == null)?.id ?? "new", gone: false };
}
