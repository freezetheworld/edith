"use client";

import { CheckIcon, CopyIcon } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function CopyButton({ text, label = "Copy", className }: { text: string | (() => string); label?: string; className?: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      aria-label={done ? "Copied" : label}
      className={className}
      onClick={async () => {
        if (await copyText(typeof text === "function" ? text() : text)) {
          setDone(true);
          setTimeout(() => setDone(false), 1400);
        }
      }}
      size="xs"
      variant="ghost"
    >
      {done ? <CheckIcon /> : <CopyIcon />}
      {done ? "Copied" : label}
    </Button>
  );
}
