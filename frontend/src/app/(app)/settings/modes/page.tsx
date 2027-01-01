import type { Metadata } from "next";
import { ModesView } from "./modes-view";

export const metadata: Metadata = { title: "Modes & skills" };

export default function Page() {
  return <ModesView />;
}
