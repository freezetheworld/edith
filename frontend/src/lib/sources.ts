import type { AgentMessage, Source, WebActivity } from "@/lib/agent";

/** Every source a chat has used, by number: what the steps saved, topped up with what is arriving live. */
export function collectSources(messages: AgentMessage[] | undefined, live?: WebActivity): Source[] {
  const byNumber = new Map<number, Source>();
  for (const message of messages ?? []) {
    if (message.kind !== "tool") continue;
    for (const source of message.data.sources ?? []) byNumber.set(source.n, { ...byNumber.get(source.n), ...source });
  }
  for (const source of Object.values(live?.sources ?? {})) byNumber.set(source.n, { ...byNumber.get(source.n), ...source });
  return [...byNumber.values()].sort((a, b) => a.n - b.n);
}
