import type { Metadata } from "next";
import { WorkspaceSettingsView } from "./workspace-settings-view";

export const metadata: Metadata = { title: "Agent workspace" };

export default function Page() {
  return <WorkspaceSettingsView />;
}
