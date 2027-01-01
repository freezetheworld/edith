import type { Metadata } from "next";
import { MemoryView } from "./memory-view";

export const metadata: Metadata = { title: "Memory & charter" };

export default function Page() {
  return <MemoryView />;
}
