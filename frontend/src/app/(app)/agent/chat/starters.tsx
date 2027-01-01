"use client";

import { STARTER_ROWS, type Starter } from "@/lib/agent";

/**
 * 32 pills dealt into 17 rows of six. Stepping through the list by 3 inside a row and 5 between rows keeps neighbours from
 * the same theme apart; six per row is enough to fill a row while it drifts. Some pills appear in several rows, at different places.
 */
const ROWS = 17;
const PER_ROW = 6;
const ALL: Starter[] = STARTER_ROWS.flatMap((row) => row.pills);
const DEALT: Starter[][] = Array.from({ length: ROWS }, (_, r) => Array.from({ length: PER_ROW }, (_, k) => ALL[(r * 5 + k * 3) % ALL.length] as Starter));

/*
 * The diamond: two diagonal bands intersected make a square turned 45 degrees with soft edges, so the pills fade into the
 * dark toward every corner. The clip-path is the same shape cut hard where the mask is already clear, so the invisible
 * pills in the corners cannot be clicked by accident.
 */
const DIAMOND_MASK = "linear-gradient(to bottom left, transparent 16%, #000 38%, #000 62%, transparent 84%), linear-gradient(to bottom right, transparent 16%, #000 38%, #000 62%, transparent 84%)";
const DIAMOND_CLIP = "polygon(32% 0, 68% 0, 100% 32%, 100% 68%, 68% 100%, 32% 100%, 0 68%, 0 32%)";

function Pill({ pill, onPick, hidden }: { pill: Starter; onPick: (prompt: string) => void; hidden?: boolean }) {
  return (
    <button
      aria-hidden={hidden || undefined}
      className="hover-lift group flex shrink-0 items-center gap-2 whitespace-nowrap rounded-full border bg-card/70 py-0.5 ps-0.5 pe-3 text-start outline-none backdrop-blur-sm focus-visible:ring-2 focus-visible:ring-ring"
      onClick={() => onPick(pill.prompt)}
      tabIndex={hidden ? -1 : undefined}
      title={pill.prompt}
      type="button"
    >
      <span aria-hidden="true" className="grid size-6 shrink-0 place-items-center rounded-full bg-brand-soft text-sm leading-none ring-1 ring-brand/25">
        {pill.emoji}
      </span>
      <span className="text-[0.72rem]">{pill.label}</span>
    </button>
  );
}

/**
 * The empty chat: one cluster of pills in the middle of the screen, cut to a diamond, fading to darkness at its edges.
 * Rows drift sideways in alternating directions (and stop under your pointer so you can click). Nothing scrolls.
 */
export function Starters({ onPick }: { onPick: (prompt: string) => void }) {
  return (
    <div className="relative mx-auto h-[min(44rem,74vh)] w-full max-w-[72rem]" role="group" aria-label="Example prompts">
      <span aria-hidden="true" className="pointer-events-none absolute inset-[12%] rounded-full bg-brand/10 blur-3xl" />
      <div
        className="absolute inset-0 flex flex-col justify-between py-1"
        style={{
          maskImage: DIAMOND_MASK,
          WebkitMaskImage: DIAMOND_MASK,
          maskComposite: "intersect",
          WebkitMaskComposite: "source-in",
          clipPath: DIAMOND_CLIP,
        }}
      >
        {DEALT.map((pills, r) => (
          <div className="drift-row anim-rise" key={r} style={{ "--d": `${500 + r * 45}ms` } as React.CSSProperties}>
            <div
              className={`drift flex w-max gap-2.5 ${r % 2 ? "drift-back" : ""}`}
              style={{ "--t": `${50 + ((r * 7) % 6) * 7}s`, animationDelay: `-${(r * 17) % 47}s` } as React.CSSProperties}
            >
              {pills.map((pill, k) => (
                <Pill key={`${r}-${k}`} onPick={onPick} pill={pill} />
              ))}
              {pills.map((pill, k) => (
                <Pill hidden key={`copy-${r}-${k}`} onPick={onPick} pill={pill} />
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
