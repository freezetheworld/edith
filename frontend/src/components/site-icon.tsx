"use client";

// A site's favicon, fetched through our own backend (so no third party learns what the agent reads), with a coloured
// letter when the site has none.

import { useState } from "react";
import { cn } from "@/lib/utils";

const hue = (domain: string) => [...domain].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

export function SiteIcon({ domain, className }: { domain: string; className?: string }) {
  const [failed, setFailed] = useState(false);
  const bare = domain.replace(/^www\./, "");
  if (failed || !bare) {
    return (
      <span aria-hidden="true" className={cn("flex shrink-0 items-center justify-center rounded-md font-semibold text-[0.65rem] text-white uppercase", className)} style={{ background: `hsl(${hue(bare)} 45% 38%)` }}>
        {bare[0] ?? "?"}
      </span>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img alt="" className={cn("shrink-0 rounded-md bg-white/90 object-contain p-0.5", className)} loading="lazy" onError={() => setFailed(true)} referrerPolicy="no-referrer" src={`/api/v1/web/favicon?domain=${encodeURIComponent(bare)}`} />
  );
}
