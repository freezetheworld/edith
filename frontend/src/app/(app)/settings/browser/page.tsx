import type { Metadata } from "next";
import { BrowserSettingsView } from "./browser-settings-view";

export const metadata: Metadata = { title: "Agent browser" };

export default function Page() {
  return <BrowserSettingsView />;
}
