"use client";

import { usePathname } from "next/navigation";

/** Each settings tab rises in when you switch to it. */
export function SettingsContent({ children }: { children: React.ReactNode }) {
  return (
    <div className="anim-rise min-w-0" key={usePathname()}>
      {children}
    </div>
  );
}
