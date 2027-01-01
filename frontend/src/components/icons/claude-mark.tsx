import { cn } from "@/lib/utils";

type Props = { className?: string; strokeWidth?: number };

// Claude's spark as one colour, drawn as a mask so it takes the text colour in both themes (like ProviderLogo). The SVG
// lives in public/logos/claude.svg with no colour of its own. strokeWidth is accepted so this can stand in for a lucide
// icon in the rail and menus; a filled mark has no stroke.
export function ClaudeMark({ className }: Props) {
  const mask = "url(/logos/claude.svg)";
  return (
    <span
      aria-hidden="true"
      className={cn("inline-block size-4 shrink-0 bg-current", className)}
      style={{
        WebkitMaskImage: mask,
        maskImage: mask,
        WebkitMaskRepeat: "no-repeat",
        maskRepeat: "no-repeat",
        WebkitMaskPosition: "center",
        maskPosition: "center",
        WebkitMaskSize: "contain",
        maskSize: "contain",
      }}
    />
  );
}
