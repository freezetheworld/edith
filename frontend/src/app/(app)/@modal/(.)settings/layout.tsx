import { SettingsModal } from "../../settings/settings-modal";

// Settings opened from inside the app: the same tabs, in a modal over the page you were on.
export default function InterceptedSettings({ children }: { children: React.ReactNode }) {
  return <SettingsModal intercepted>{children}</SettingsModal>;
}
