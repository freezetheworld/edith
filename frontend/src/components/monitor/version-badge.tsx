"use client";

import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";

// Filled in by your deploy script at build time (NEXT_PUBLIC_SANCTUARY_*); empty on a dev server.
const BUILD = process.env.NEXT_PUBLIC_SANCTUARY_BUILD ?? "";
const COMMIT = process.env.NEXT_PUBLIC_SANCTUARY_COMMIT ?? "";
const DEPLOYED_AT = process.env.NEXT_PUBLIC_SANCTUARY_DEPLOYED_AT ?? "";

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    weekday: "short", day: "numeric", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short",
  });
}

/** The small build number at the bottom of the left rail; hover shows exactly when it was deployed. */
export function VersionBadge() {
  const label = BUILD ? `#${BUILD}` : "dev";
  const dirty = COMMIT.endsWith("+");
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <span
            aria-label={BUILD ? `Build ${BUILD}, deployed ${when(DEPLOYED_AT)}` : "Development build"}
            className="mt-auto mb-1 cursor-default rounded px-1 font-mono text-[10px] leading-4 text-muted-foreground tabular-nums hover:text-foreground"
            tabIndex={0}
          />
        }
      >
        {label}
      </TooltipTrigger>
      <TooltipPopup side="right" sideOffset={10}>
        <span className="flex max-w-64 flex-col gap-0.5 text-start">
          {BUILD ? (
            <>
              <span className="font-medium">Build {BUILD}</span>
              <span className="text-xs opacity-80">Deployed {when(DEPLOYED_AT)}</span>
              {COMMIT && (
                <span className="font-mono text-xs opacity-80">
                  {COMMIT.replace(/\+$/, "")}
                  {dirty ? " + local changes" : ""}
                </span>
              )}
            </>
          ) : (
            <>
              <span className="font-medium">Development</span>
              <span className="text-xs opacity-80">Running from this PC, not a deploy</span>
            </>
          )}
        </span>
      </TooltipPopup>
    </Tooltip>
  );
}
