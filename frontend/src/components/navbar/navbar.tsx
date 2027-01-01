"use client";

import { SearchIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Fragment } from "react";
import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { crumbs } from "@/lib/nav";
import { useAgentSelect } from "@/components/agent-events";
import { useOpenPalette } from "./command-palette";
import { AiAccounts } from "./ai-accounts";
import { Schedules } from "./schedules";
import { StatusStrip } from "./status-strip";
import { SystemPulse } from "./system-pulse";
import { UserMenu } from "./user-menu";

export function Navbar() {
  const pathname = usePathname();
  const openPalette = useOpenPalette();
  const trail = crumbs(pathname);
  const working = useAgentSelect((s) => s.sessions.some((x) => x.status === "running"));
  return (
    <header className="sticky top-0 z-20 h-12 shrink-0 border-b bg-background/85 backdrop-blur">
      <div className="flex h-full items-center gap-3 px-3 sm:px-4">
        <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-sm">
          <Link className="flex items-center gap-2 rounded-sm font-heading font-semibold text-base outline-none focus-visible:ring-2 focus-visible:ring-ring" href="/agent">
            <Logo busy={working} />
            Sanctuary
          </Link>
          {trail.map((label, i) => (
            <Fragment key={`${pathname}-${label}`}>
              <span aria-hidden="true" className="text-muted-foreground">/</span>
              <span aria-current={i === trail.length - 1 ? "page" : undefined} className="anim-rise truncate font-medium" style={{ "--d": `${i * 80}ms` } as React.CSSProperties}>{label}</span>
            </Fragment>
          ))}
        </nav>

        <button
          className="ms-auto flex h-8 w-full max-w-xs items-center gap-2 rounded-full border px-3 text-muted-foreground text-sm outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring max-sm:hidden"
          onClick={openPalette}
          type="button"
        >
          <SearchIcon className="size-3.5" />
          <span className="flex-1 text-start">Search…</span>
          <Kbd>Ctrl K</Kbd>
        </button>
        <Button aria-label="Search" className="ms-auto sm:hidden" onClick={openPalette} size="icon-sm" variant="ghost">
          <SearchIcon />
        </Button>

        <Schedules />
        <SystemPulse />
        <AiAccounts />
        <StatusStrip />
        <UserMenu />
      </div>
    </header>
  );
}
