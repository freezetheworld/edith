"use client";

import { useCallback, useSyncExternalStore } from "react";

/** A string setting remembered in this browser (view modes, densities). Safe to render on the server. */
export function useLocalSetting<T extends string>(key: string, fallback: T): [T, (next: T) => void] {
  const event = `sanctuary:setting:${key}`;
  const subscribe = useCallback(
    (onChange: () => void) => {
      window.addEventListener(event, onChange);
      window.addEventListener("storage", onChange);
      return () => {
        window.removeEventListener(event, onChange);
        window.removeEventListener("storage", onChange);
      };
    },
    [event],
  );
  const value = useSyncExternalStore(
    subscribe,
    () => (localStorage.getItem(`sanctuary:${key}`) as T | null) ?? fallback,
    () => fallback,
  );
  const set = useCallback(
    (next: T) => {
      localStorage.setItem(`sanctuary:${key}`, next);
      window.dispatchEvent(new Event(event));
    },
    [key, event],
  );
  return [value, set];
}
