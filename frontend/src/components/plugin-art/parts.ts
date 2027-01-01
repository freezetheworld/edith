// Pieces several drawings share: standing panels, window chrome, pages, arrowheads.

import type { Ink, P2, P3 } from "./ink";

/** A thin upright panel whose front face is at y; returns that face's map (u along x, v up, from its bottom-left). */
export function panel(k: Ink, x: number, y: number, z: number, w: number, h: number, depth = 0.2) {
  k.box(x, y - depth, z, w, depth, h);
  return k.L(x, y, z);
}

/** Window chrome on a face: a title rule and three dots. */
export function chrome(k: Ink, w: number, h: number) {
  k.line([0, h - 0.55], [w, h - 0.55]);
  k.faint(() => {
    for (let i = 0; i < 3; i++) k.circle(0.3 + i * 0.28, h - 0.28, 0.08);
  }, 0.7);
}

/** A page with a folded top-right corner, from (x, y). */
export function page(k: Ink, x: number, y: number, w: number, h: number, fold = 0.6) {
  k.poly(
    [
      [x, y],
      [x + w, y],
      [x + w, y + h - fold],
      [x + w - fold, y + h],
      [x, y + h],
    ],
    true,
  );
  k.poly([
    [x + w - fold, y + h],
    [x + w - fold, y + h - fold],
    [x + w, y + h - fold],
  ]);
}

/** Arrowhead at tip, pointing away from from. */
export function head(k: Ink, from: P2, tip: P2, size = 0.35) {
  const a = Math.atan2(tip[1] - from[1], tip[0] - from[0]);
  for (const s of [-1, 1]) k.line(tip, [tip[0] - Math.cos(a + s * 0.5) * size, tip[1] - Math.sin(a + s * 0.5) * size]);
}

/** Arrowhead in 3D, drawn in the plane of the direction and the vertical (or x if vertical). */
export function head3(k: Ink, from: P3, tip: P3, size = 0.35) {
  const d = [tip[0] - from[0], tip[1] - from[1], tip[2] - from[2]];
  const L = Math.hypot(d[0], d[1], d[2]) || 1;
  const u = d.map((c) => c / L);
  const side = Math.abs(u[2]) > 0.9 ? [1, 0, 0] : [0, 0, 1];
  for (const s of [-1, 1]) k.line3(tip, [0, 1, 2].map((i) => tip[i] - u[i] * size + side[i] * s * size * 0.55) as P3);
}

/** A tick mark (check) inside a w×w square from (x, y). */
export function tick(k: Ink, x: number, y: number, w: number) {
  k.poly([
    [x + w * 0.2, y + w * 0.5],
    [x + w * 0.42, y + w * 0.25],
    [x + w * 0.82, y + w * 0.78],
  ]);
}

/** A magnifier: lens at (cx, cy) radius r, handle down-right. */
export function lens(k: Ink, cx: number, cy: number, r: number) {
  k.circle(cx, cy, r);
  k.faint(() => k.circle(cx, cy, r * 0.72, 100, 160), 0.6);
  k.weight(1.3, () => k.line([cx + r * 0.72, cy - r * 0.72], [cx + r * 1.6, cy - r * 1.6]));
}

/** A rack of server units on a face of width w, from height v0, n units of height uh. */
export function units(k: Ink, w: number, v0: number, n: number, uh: number, lit = -1) {
  for (let i = 0; i < n; i++) {
    const v = v0 + i * uh;
    k.rect(0.25, v + 0.08, w - 0.5, uh - 0.16);
    k.faint(() => {
      for (let s = 0; s < 4; s++) k.line([0.6 + s * 0.22, v + 0.22], [0.6 + s * 0.22, v + uh - 0.22]);
    }, 0.6);
    if (i === lit) k.accent(() => k.circle(w - 0.6, v + uh / 2, 0.09));
    else k.circle(w - 0.6, v + uh / 2, 0.07);
  }
}
