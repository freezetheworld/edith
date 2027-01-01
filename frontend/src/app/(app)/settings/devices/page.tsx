import type { Metadata } from "next";
import { DevicesView } from "./devices-view";

export const metadata: Metadata = { title: "Devices" };

export default function Page() {
  return <DevicesView />;
}
