import AgentPage from "../agent/page";
import { SettingsModal } from "./settings-modal";

// A direct visit or reload of /settings/*: the agent page behind, settings floating over it.
export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <AgentPage />
      <SettingsModal>{children}</SettingsModal>
    </>
  );
}
