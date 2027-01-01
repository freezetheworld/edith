"use client";

import { useApi } from "@/hooks/use-api";
import type { Provider } from "@/lib/providers";

export function useProviders() {
  return useApi<Provider[]>("/providers");
}
