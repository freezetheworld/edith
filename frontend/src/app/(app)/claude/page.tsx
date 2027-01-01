import type { Metadata } from "next";
import { PageShell } from "@/components/studio-ui";
import { ClaudeView } from "./claude-view";

export const metadata: Metadata = { title: "Claude" };

export default function Page() {
  return (
    <PageShell className="flex flex-col gap-0 px-0 py-0 sm:px-0 lg:h-[calc(100dvh-3rem)] lg:min-h-0 lg:overflow-hidden" full>
      <ClaudeView />
    </PageShell>
  );
}
