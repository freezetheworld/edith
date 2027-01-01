import type { Metadata } from "next";
import { AboutView } from "./about-view";

export const metadata: Metadata = { title: "About this agent" };

export default function Page() {
  return <AboutView />;
}
