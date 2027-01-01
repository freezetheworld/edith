import { SparklesIcon } from "lucide-react";
import { logoFor } from "@/lib/providers";
import { cn } from "@/lib/utils";

// Brand marks live in public/logos as single-colour SVGs (LobeHub icon set). Drawing them as a mask lets them take the
// text colour, so they read in light and dark. Unknown providers get the generic mark.
export function ProviderLogo({ baseUrl, className }: { baseUrl: string; className?: string }) {
  const logo = logoFor(baseUrl);
  if (!logo) return <SparklesIcon aria-hidden="true" className={cn("size-4 shrink-0", className)} strokeWidth={1.5} />;
  const mask = `url(/logos/${logo}.svg)`;
  return (
    <span
      aria-hidden="true"
      className={cn("inline-block size-4 shrink-0 bg-current", className)}
      style={{ WebkitMaskImage: mask, maskImage: mask, WebkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat", WebkitMaskPosition: "center", maskPosition: "center", WebkitMaskSize: "contain", maskSize: "contain" }}
    />
  );
}
