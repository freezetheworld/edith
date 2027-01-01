"use client";

import { useCallback, useSyncExternalStore } from "react";

export type Theme = "light" | "dark" | "system";
const EVENT = "sanctuary:theme";

function read(): Theme {
  const stored = typeof localStorage === "undefined" ? null : localStorage.getItem("theme");
  return stored === "light" || stored === "system" ? stored : "dark"; // same default as the script in layout.tsx
}

function apply(theme: Theme) {
  const dark = theme === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

const subscribe = (onChange: () => void) => {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
};

export function useTheme() {
  const theme = useSyncExternalStore(subscribe, read, () => "dark" as Theme);
  const setTheme = useCallback((next: Theme) => {
    localStorage.setItem("theme", next);
    apply(next);
    window.dispatchEvent(new Event(EVENT));
  }, []);
  return { theme, setTheme };
}
