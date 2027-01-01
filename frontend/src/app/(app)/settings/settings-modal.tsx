"use client";

import { useRouter } from "next/navigation";
import { Dialog, DialogDescription, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { SettingsContent } from "./settings-content";
import { SettingsNav } from "./settings-nav";

/**
 * Settings as one big modal. Opened from inside the app it floats over the page you were on (the @modal slot
 * intercepts /settings/*) and closing goes back there; opened from a link or a reload it floats over the agent page
 * and closing goes to /agent.
 */
export function SettingsModal({ children, intercepted = false }: { children: React.ReactNode; intercepted?: boolean }) {
  const router = useRouter();
  const close = () => (intercepted ? router.back() : router.push("/agent"));
  return (
    <Dialog onOpenChange={(open) => !open && close()} open>
      <DialogPopup className="h-[min(92dvh,64rem)] w-[min(96vw,90rem)] max-w-none overflow-hidden">
        <div className="flex shrink-0 flex-col gap-0.5 border-b px-6 py-4 pe-14">
          <DialogTitle className="font-heading font-semibold text-lg">Settings</DialogTitle>
          <DialogDescription className="text-xs">Connections and defaults shared across Sanctuary.</DialogDescription>
        </div>
        <div className="grid min-h-0 flex-1 md:grid-cols-[14rem_minmax(0,1fr)]">
          <div className="min-h-0 overflow-x-auto border-b p-3 md:overflow-y-auto md:border-e md:border-b-0">
            <SettingsNav />
          </div>
          <div className="min-h-0 overflow-y-auto p-6">
            <SettingsContent>{children}</SettingsContent>
          </div>
        </div>
      </DialogPopup>
    </Dialog>
  );
}
