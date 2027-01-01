"use client";

// Text that moves: words that arrive one by one, a typewriter that cycles phrases, numbers that count up, and a small
// burst of confetti for a finished goal. All of it is decoration; the text is in the DOM from the first paint.

import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";

/** Each word fades up out of a blur, one after the other. `base` delays the whole line. */
export function AnimatedWords({ text, base = 0, className }: { text: string; base?: number; className?: string }) {
  return (
    <span aria-label={text} className={className}>
      {text.split(" ").map((word, i) => (
        <span aria-hidden="true" className="word" key={`${word}-${i}`} style={{ "--i": i, "--base": `${base}ms` } as React.CSSProperties}>
          {word}
          {i < text.split(" ").length - 1 ? " " : ""}
        </span>
      ))}
    </span>
  );
}

/** Types each phrase out, holds it, deletes it, and moves on. Returns the text shown right now. */
export function useTypewriter(phrases: readonly string[], active = true) {
  const [shown, setShown] = useState("");
  useEffect(() => {
    if (!active || phrases.length === 0) return;
    let phrase = 0;
    let at = 0;
    let deleting = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = () => {
      const full = phrases[phrase]!;
      at += deleting ? -2 : 1;
      setShown(full.slice(0, Math.max(at, 0)));
      let wait = deleting ? 16 : 38 + Math.random() * 40;
      if (!deleting && at >= full.length) {
        deleting = true;
        wait = 1800;
      } else if (deleting && at <= 0) {
        deleting = false;
        phrase = (phrase + 1) % phrases.length;
        wait = 350;
      }
      timer = setTimeout(tick, wait);
    };
    timer = setTimeout(tick, 600);
    return () => clearTimeout(timer);
  }, [phrases, active]);
  return shown;
}

/** A number that rolls up to its value. */
export function CountUp({ value, className }: { value: number; className?: string }) {
  const [shown, setShown] = useState(0);
  const from = useRef(0);
  useEffect(() => {
    const start = performance.now();
    const origin = from.current;
    let frame = 0;
    const step = (now: number) => {
      const t = Math.min((now - start) / 900, 1);
      const eased = 1 - (1 - t) ** 3;
      setShown(Math.round(origin + (value - origin) * eased));
      if (t < 1) frame = requestAnimationFrame(step);
      else from.current = value;
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return <span className={cn("tabular-nums", className)}>{shown}</span>;
}

/** Sparks that fly out from a point once, for a goal that is done. Remove it from the page when it finishes. */
export function Burst({ onDone }: { onDone?: () => void }) {
  useEffect(() => {
    const t = setTimeout(() => onDone?.(), 1000);
    return () => clearTimeout(t);
  }, [onDone]);
  return (
    <span aria-hidden="true" className="pointer-events-none absolute start-4 top-4 z-20">
      {Array.from({ length: 16 }, (_, i) => {
        const angle = (i / 16) * Math.PI * 2;
        const reach = 38 + (i % 3) * 16;
        return <span className="burst-dot absolute size-1.5 rounded-full bg-brand" key={i} style={{ "--dx": `${Math.cos(angle) * reach}px`, "--dy": `${Math.sin(angle) * reach}px` } as React.CSSProperties} />;
      })}
    </span>
  );
}
