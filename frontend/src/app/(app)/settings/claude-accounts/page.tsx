import type { Metadata } from "next";
import { ClaudeAccountsView } from "./claude-accounts-view";

export const metadata: Metadata = { title: "Claude accounts" };

export default function Page() {
  return <ClaudeAccountsView />;
}
