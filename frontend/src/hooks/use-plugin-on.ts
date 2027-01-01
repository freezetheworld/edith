import { useApi } from "@/hooks/use-api";
import type { PluginRow } from "@/lib/agent";

/** Whether an extension is switched on (docs/55): its rail button and menu item only show then. */
export function usePluginOn(name: string): boolean {
  const plugins = useApi<PluginRow[]>("/agent/plugins", { pollMs: 60_000 });
  return Boolean(plugins.data?.some((p) => p.name === name && p.state === "active"));
}
