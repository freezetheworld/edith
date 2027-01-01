"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";

import { SETTINGS_NAV as TABS } from "@/lib/nav";

export function SettingsNav() {
  const pathname = usePathname();
  return (
    <nav aria-label="Settings" className="flex gap-1 md:flex-col">
      {TABS.map(({ href, label, icon: TabIcon }) => (
        <Link
          aria-current={pathname.startsWith(href) ? "page" : undefined}
          className={cn("flex h-8 items-center gap-2.5 rounded-md px-2 text-sm outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", pathname.startsWith(href) && "bg-accent font-medium")}
          href={href}
          key={href}
          replace
        >
          <TabIcon className="size-4" />
          {label}
        </Link>
      ))}
    </nav>
  );
}
