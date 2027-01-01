"use client";

import { useApi } from "@/hooks/use-api";

export type ModelList = { models: string[]; error: string | null; /** models that may train on your prompts, with why */ flagged?: Record<string, string> };

/** Every provider's models in one request, keyed by provider id. The backend caches the answer for a few minutes. */
export function useProviderModels() {
  return useApi<Record<string, ModelList>>("/providers/models");
}
