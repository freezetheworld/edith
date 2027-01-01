"use client";

// The full-width menu. The navbar's own strip becomes its top row and grows downward: the bar's contents melt away, the
// panel opens to the full width of the screen, and everything inside rises in one after another.

import { MessagesSquareIcon, MoonIcon, SearchIcon, SunIcon, ZapIcon, ZapOffIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { useDelayedUnmount } from "@/hooks/use-delayed-unmount";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { useTheme } from "@/hooks/use-theme";
import { isCurrent, NAV, type NavItem, SETTINGS } from "@/lib/nav";
import { cn } from "@/lib/utils";
import { useMonitor } from "@/components/monitor/monitor-host";
import { useChannels } from "@/components/channels/channels-window";
import { usePluginOn } from "@/hooks/use-plugin-on";
import { ANALYTICS } from "@/lib/monitor";
import { useOpenPalette } from "./command-palette";

const EASE = "cubic-bezier(0.16, 1, 0.3, 1)";

/** Three lines that turn into a cross. The same button sits in the navbar and in the open menu, so it seems to stay put. */
export function MenuToggle({ open, onClick, className, buttonRef }: { open: boolean; onClick: () => void; className?: string; buttonRef?: React.Ref<HTMLButtonElement> }) {
  const bar = (transform: string, extra?: React.CSSProperties) => (
    <span className="absolute start-1/2 top-1/2 -ms-2.5 -mt-px block h-0.5 w-5 rounded-full bg-current" style={{ transform, transition: `transform 500ms ${EASE}, opacity 250ms ease, width 400ms ${EASE}`, ...extra }} />
  );
  return (
    <button
      aria-controls="mega-menu"
      aria-expanded={open}
      aria-label={open ? "Close menu" : "Open menu"}
      className={cn("relative size-9 shrink-0 rounded-full outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", className)}
      onClick={onClick}
      ref={buttonRef}
      type="button"
    >
      {bar(open ? "rotate(45deg)" : "translateY(-6px)")}
      {bar("translateY(0)", { opacity: open ? 0 : 1, width: open ? "0.25rem" : undefined })}
      {bar(open ? "rotate(-45deg)" : "translateY(6px)")}
    </button>
  );
}

const rise = (i: number): React.CSSProperties => ({ "--d": `${180 + i * 70}ms` }) as React.CSSProperties;

export function MegaMenu({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const openPalette = useOpenPalette();
  const monitor = useMonitor();
  const channels = useChannels();
  const channelsOn = usePluginOn("channels");
  const { theme, setTheme } = useTheme();
  const [motion, setMotion] = useLocalSetting<"lively" | "off">("motion", "lively");
  const mounted = useDelayedUnmount(open, 800); // keep the content while the panel folds back up
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    const focus = setTimeout(() => closeRef.current?.focus(), 120);
    return () => {
      window.removeEventListener("keydown", onKey);
      clearTimeout(focus);
    };
  }, [open, onClose]);

  const dark = theme === "dark" || (theme === "system" && typeof matchMedia !== "undefined" && matchMedia("(prefers-color-scheme: dark)").matches);

  return (
    <>
      <div
        aria-hidden="true"
        className={cn("fixed inset-0 z-40 bg-background/50 backdrop-blur-md transition-opacity duration-500", open ? "opacity-100" : "pointer-events-none opacity-0")}
        onClick={onClose}
      />
      <div
        aria-label="Master Menu"
        aria-modal="true"
        className={cn("fixed inset-x-0 top-0 z-50 border-b bg-background shadow-2xl transition-[opacity,box-shadow] duration-300", open ? "opacity-100" : "pointer-events-none opacity-0 shadow-none")}
        id="mega-menu"
        inert={!open}
        role="dialog"
      >
        {/* The same strip as the navbar: toggle, brand, search, new chat. */}
        <div className="flex h-12 items-center gap-3 px-3 sm:px-4">
          <MenuToggle buttonRef={closeRef} onClick={onClose} open />
          <span className="flex items-center gap-2 font-heading font-semibold text-base"><Logo />Sanctuary</span>
          <button className="ms-auto flex h-8 w-full max-w-xs items-center gap-2 rounded-full border px-3 text-muted-foreground text-sm outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring max-sm:hidden" onClick={() => { onClose(); setTimeout(openPalette, 250); }} type="button">
            <SearchIcon className="size-3.5" />
            <span className="flex-1 text-start">Search everything…</span>
            <Kbd>Ctrl K</Kbd>
          </button>
        </div>

        {/* The body unfolds downward from the strip. */}
        <div className={cn("grid transition-[grid-template-rows] duration-700", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")} style={{ transitionTimingFunction: EASE }}>
          <div className="overflow-hidden">
            {mounted && (
              <div className="grid max-h-[calc(100dvh-3rem)] gap-x-10 gap-y-6 overflow-y-auto px-4 pt-5 pb-6 sm:px-6 ">
                <h1 className="anim-rise col-span-full -mb-2 font-heading font-semibold text-lg" style={rise(0)}>Master Menu</h1>
                <nav aria-label="Master Menu" className="flex flex-col gap-5">
                  <ul className="anim-rise grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-1" style={rise(0)}>
                    {NAV.map((item, i) => (
                      <li key={item.href}>
                        <Tile current={isCurrent(pathname, item.href)} delay={rise(i + 1)} item={item} onClick={onClose} />
                      </li>
                    ))}
                    <li>
                      <Tile current={isCurrent(pathname, SETTINGS.href)} delay={rise(NAV.length + 1)} item={SETTINGS} onClick={onClose} />
                    </li>
                    {/* The rail is hidden on phones, so there the menu is the way to it. */}
                  <li className="md:hidden">
                    <button className={cn("group anim-rise flex w-full items-center gap-3 rounded-xl p-2 text-start outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring", "hover:bg-accent")} onClick={() => { onClose(); setTimeout(() => monitor.open(ANALYTICS.id), 250); }} style={rise(NAV.length + 2)} type="button">
                      <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted motion-control group-hover:bg-brand-soft group-hover:text-brand"><ANALYTICS.icon className="size-[1.1rem]" strokeWidth={1.6} /></span>
                      <span className="flex min-w-0 flex-col"><span className="truncate font-medium text-sm">{ANALYTICS.label}</span><span className="truncate text-muted-foreground text-xs">{ANALYTICS.description}</span></span>
                    </button>
                  </li>
                  {channelsOn && (
                  <li className="md:hidden">
                    <button className={cn("group anim-rise flex w-full items-center gap-3 rounded-xl p-2 text-start outline-none motion-control focus-visible:ring-2 focus-visible:ring-ring", "hover:bg-accent")} onClick={() => { onClose(); setTimeout(() => channels.open(), 250); }} style={rise(NAV.length + 3)} type="button">
                      <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted motion-control group-hover:bg-brand-soft group-hover:text-brand"><MessagesSquareIcon className="size-[1.1rem]" strokeWidth={1.6} /></span>
                      <span className="flex min-w-0 flex-col"><span className="truncate font-medium text-sm">Channels</span><span className="truncate text-muted-foreground text-xs">Talk to EDITH from WhatsApp and more</span></span>
                    </button>
                  </li>
                  )}
                  </ul>
                </nav>

                <div className="anim-rise flex flex-wrap items-center gap-3 border-t pt-4 text-muted-foreground text-xs " style={rise(NAV.length + 3)}>
                  <span className="flex items-center gap-1.5"><Kbd>Ctrl K</Kbd> search everything</span>
                  <span className="flex items-center gap-1.5"><Kbd>/</Kbd> commands in a chat</span>
                  <span className="flex items-center gap-1.5"><Kbd>Esc</Kbd> close</span>
                  <span className="ms-auto flex gap-1">
                    <Button aria-pressed={dark} onClick={() => setTheme(dark ? "light" : "dark")} size="sm" variant="ghost">{dark ? <MoonIcon /> : <SunIcon />} {dark ? "Dark" : "Light"}</Button>
                    <Button aria-pressed={motion === "lively"} onClick={() => { const next = motion === "lively" ? "off" : "lively"; document.documentElement.dataset.motionLevel = next; setMotion(next); }} size="sm" variant="ghost">{motion === "lively" ? <ZapIcon /> : <ZapOffIcon />} Motion {motion === "lively" ? "on" : "off"}</Button>
                  </span>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </>
  );
}

/** One tool: a small icon, its name and a line about it. The menu can hold dozens of these. */
function Tile({ item, current, delay, onClick }: { item: NavItem; current: boolean; delay: React.CSSProperties; onClick: () => void }) {
  const Icon = item.icon;
  return (
    <Link
      aria-current={current ? "page" : undefined}
      className={cn("group anim-rise flex items-center gap-3 rounded-xl p-2 outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring", current && "bg-accent")}
      href={item.href}
      onClick={onClick}
      style={delay}
    >
      <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted motion-control group-hover:bg-brand-soft group-hover:text-brand", current && "bg-brand-soft text-brand")}>
        <Icon className="size-[1.1rem]" strokeWidth={1.6} />
      </span>
      <span className="flex min-w-0 flex-col">
        <span className="truncate font-medium text-sm">{item.label}</span>
        {item.description && <span className="truncate text-muted-foreground text-xs">{item.description}</span>}
      </span>
    </Link>
  );
}
