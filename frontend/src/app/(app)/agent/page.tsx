import type { Metadata } from "next";
import { PageShell } from "@/components/studio-ui";
import { AgentView } from "./agent-view";

export const metadata: Metadata = { title: "Agent" };

export default function Page() {
  return (
    <PageShell className="flex flex-col gap-0 px-0 py-0 sm:px-0 lg:h-[calc(100dvh-3rem)] lg:min-h-0 lg:overflow-hidden" full>
      <AgentView />
    </PageShell>
  );
}
