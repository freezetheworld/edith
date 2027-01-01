// The mark: a doorway with one blue point inside it. It draws itself on load and the point breathes while an agent works.
export function Logo({ className, busy }: { className?: string; busy?: boolean }) {
  return (
    <svg aria-hidden="true" className={className} fill="none" height="22" viewBox="0 0 32 32" width="22">
      <path className="draw" d="M7 27V15a9 9 0 0 1 18 0v12" stroke="currentColor" strokeLinecap="round" strokeWidth="2.6" style={{ "--len": 56 } as React.CSSProperties} />
      <circle className={busy ? "motion-safe:animate-pulse" : "anim-pop"} cx="16" cy="19" fill="var(--brand)" r={busy ? 3.4 : 2.6} style={{ "--d": "700ms", transformOrigin: "16px 19px" } as React.CSSProperties} />
    </svg>
  );
}
