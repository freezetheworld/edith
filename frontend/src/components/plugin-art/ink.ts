// The line-art look, as plain SVG: white hairlines on black, amber accents that glow, every line drawing
// itself in. Drawings are authored in a small 3D space and projected with a gentle three-quarter view, so they read
// as wireframe objects on a stage rather than flat icons.

export type P2 = [number, number];
export type P3 = [number, number, number];
export type Stroke = { d: string; accent: boolean; opacity: number; width: number };
type Map2 = (u: number, v: number) => P2;

export const VIEW_W = 240;
export const VIEW_H = 120;
const S = 11.5; // px per unit
const OX = 120;
const OY = 83;

/** Three-quarter projection: x runs right and a little down, y comes towards you (down-left), z is up. */
export const proj = ([x, y, z]: P3): P2 => [OX + (x * 0.96 - y * 0.62) * S, OY + (x * 0.26 + y * 0.36 - z) * S];

const TAU = Math.PI * 2;
const f = (n: number) => (Math.round(n * 10) / 10).toString();

export class Ink {
  strokes: Stroke[] = [];
  private acc = false;
  private op = 1;
  private w = 0.7;
  private map: Map2 = (u, v) => [u, v];

  /* ----------------------------- modifiers ----------------------------- */

  accent(fn: () => void) {
    const prev = this.acc;
    this.acc = true;
    fn();
    this.acc = prev;
    return this;
  }
  faint(fn: () => void, o = 0.4) {
    const prev = this.op;
    this.op = prev * o;
    fn();
    this.op = prev;
    return this;
  }
  weight(w: number, fn: () => void) {
    const prev = this.w;
    this.w = w;
    fn();
    this.w = prev;
    return this;
  }
  /** Draw 2D content (u right, v up) through a map, e.g. onto a face of a box. */
  on(map: Map2, fn: () => void) {
    const prev = this.map;
    this.map = map;
    fn();
    this.map = prev;
    return this;
  }
  /** Front face (y fixed): u along x, v along z. */
  L = (x0: number, y: number, z0: number): Map2 => (u, v) => proj([x0 + u, y, z0 + v]);
  /** Right face (x fixed): u runs back (towards -y), v along z. */
  R = (x: number, y0: number, z0: number): Map2 => (u, v) => proj([x, y0 - u, z0 + v]);
  /** Top face (z fixed): u along x, v runs back (towards -y). */
  T = (x0: number, y0: number, z: number): Map2 => (u, v) => proj([x0 + u, y0 - v, z]);

  private emit(pts: P2[], closed = false) {
    if (pts.length < 2) return this;
    const d = `M${pts.map(([x, y]) => `${f(x)} ${f(y)}`).join("L")}${closed ? "Z" : ""}`;
    this.strokes.push({ d, accent: this.acc, opacity: this.op, width: this.w });
    return this;
  }

  /* ------------------------------ 2D (mapped) ------------------------------ */

  line(a: P2, b: P2) {
    return this.emit([this.map(...a), this.map(...b)]);
  }
  poly(pts: P2[], closed = false) {
    return this.emit(
      pts.map((p) => this.map(...p)),
      closed,
    );
  }
  rect(x: number, y: number, w: number, h: number) {
    return this.poly(
      [
        [x, y],
        [x + w, y],
        [x + w, y + h],
        [x, y + h],
      ],
      true,
    );
  }
  rrect(x: number, y: number, w: number, h: number, r: number) {
    const pts: P2[] = [];
    const corners: [number, number, number][] = [
      [x + w - r, y + h - r, 0],
      [x + r, y + h - r, 90],
      [x + r, y + r, 180],
      [x + w - r, y + r, 270],
    ];
    for (const [cx, cy, a0] of corners)
      for (let i = 0; i <= 5; i++) {
        const a = ((a0 + i * 18) * Math.PI) / 180;
        pts.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r]);
      }
    return this.poly(pts, true);
  }
  /** Circle or arc; angles in degrees, counter-clockwise from +u. */
  circle(cx: number, cy: number, r: number, a0 = 0, a1 = 360, ry = r) {
    const full = Math.abs(a1 - a0) >= 360;
    const n = Math.max(6, Math.round(Math.abs(a1 - a0) / 7.5));
    const pts: P2[] = [];
    for (let i = 0; i <= (full ? n - 1 : n); i++) {
      const a = ((a0 + ((a1 - a0) * i) / n) * Math.PI) / 180;
      pts.push([cx + Math.cos(a) * r, cy + Math.sin(a) * ry]);
    }
    return this.poly(pts, full);
  }
  /** Quadratic curve a → b bending towards c. */
  curve(a: P2, c: P2, b: P2, n = 18) {
    const pts: P2[] = [];
    for (let i = 0; i <= n; i++) {
      const t = i / n;
      const u = 1 - t;
      pts.push([u * u * a[0] + 2 * u * t * c[0] + t * t * b[0], u * u * a[1] + 2 * u * t * c[1] + t * t * b[1]]);
    }
    return this.poly(pts);
  }
  dashed(a: P2, b: P2, dash = 0.3) {
    const L = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const n = Math.max(1, Math.floor(L / (dash * 2)));
    for (let i = 0; i < n; i++) {
      const t0 = i / n;
      const t1 = t0 + 0.5 / n;
      this.line([a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0], [a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1]);
    }
    return this;
  }
  /** Lines of "text": a row of short bars with gaps, read left to right. */
  text(x: number, y: number, widths: number[], gap = 0.25) {
    let at = x;
    for (const w of widths) {
      this.line([at, y], [at + w, y]);
      at += w + gap;
    }
    return this;
  }

  /* ---------------------------------- 3D ---------------------------------- */

  line3(a: P3, b: P3) {
    return this.emit([proj(a), proj(b)]);
  }
  poly3(pts: P3[], closed = false) {
    return this.emit(pts.map(proj), closed);
  }
  curve3(a: P3, c: P3, b: P3, n = 24) {
    const pts: P3[] = [];
    for (let i = 0; i <= n; i++) {
      const t = i / n;
      const u = 1 - t;
      pts.push([0, 1, 2].map((k) => u * u * a[k] + 2 * u * t * c[k] + t * t * b[k]) as P3);
    }
    return this.poly3(pts);
  }
  dashed3(a: P3, b: P3, dash = 0.25) {
    const L = Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
    const n = Math.max(1, Math.floor(L / (dash * 2)));
    const at = (t: number): P3 => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
    for (let i = 0; i < n; i++) this.line3(at(i / n), at((i + 0.5) / n));
    return this;
  }
  /** Wireframe box from its back-left-bottom corner; the three edges hidden behind it are drawn faint. */
  box(x: number, y: number, z: number, w: number, d: number, h: number) {
    const X = x + w;
    const Y = y + d;
    const Z = z + h;
    this.poly3(
      [
        [x, Y, z],
        [X, Y, z],
        [X, Y, Z],
        [x, Y, Z],
      ],
      true,
    );
    this.poly3([
      [X, Y, z],
      [X, y, z],
      [X, y, Z],
      [X, Y, Z],
    ]);
    this.poly3([
      [x, Y, Z],
      [x, y, Z],
      [X, y, Z],
    ]);
    this.faint(() => {
      this.line3([x, y, z], [X, y, z]);
      this.line3([x, y, z], [x, Y, z]);
      this.line3([x, y, z], [x, y, Z]);
    }, 0.35);
    return this;
  }
  /** Circle lying flat at height z (an ellipse on screen); angles in degrees. */
  ring(cx: number, cy: number, z: number, r: number, a0 = 0, a1 = 360) {
    const full = Math.abs(a1 - a0) >= 360;
    const n = Math.max(6, Math.round(Math.abs(a1 - a0) / 7.5));
    const pts: P3[] = [];
    for (let i = 0; i <= (full ? n - 1 : n); i++) {
      const a = ((a0 + ((a1 - a0) * i) / n) * Math.PI) / 180;
      pts.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r, z]);
    }
    return this.poly3(pts, full);
  }
  /** Upright cylinder: rims, silhouette, the back half of the bottom rim faint. */
  cyl(cx: number, cy: number, z: number, r: number, h: number) {
    // Silhouette points: where the rim's screen x is extreme (direction (0.96, -0.62) on the floor).
    const a = (Math.atan2(-0.62, 0.96) * 180) / Math.PI;
    this.ring(cx, cy, z + h, r);
    this.ring(cx, cy, z, r, a, a + 180);
    this.faint(() => this.ring(cx, cy, z, r, a + 180, a + 360), 0.35);
    for (const s of [a, a + 180]) {
      const t = (s * Math.PI) / 180;
      const px = cx + Math.cos(t) * r;
      const py = cy + Math.sin(t) * r;
      this.line3([px, py, z], [px, py, z + h]);
    }
    return this;
  }
  /** A wireframe sphere: outline, equator and one meridian. */
  sphere(c: P3, r: number, meridians = 1) {
    const [sx, sy] = proj(c);
    const pr = r * S * 1.06;
    this.on(
      (u, v) => [sx + u, sy - v],
      () => this.circle(0, 0, pr),
    );
    this.ring(c[0], c[1], c[2], r);
    for (let m = 0; m < meridians; m++) {
      const t = (m / meridians) * Math.PI + 0.5;
      const pts: P3[] = [];
      for (let i = 0; i < 48; i++) {
        const a = (i / 48) * TAU;
        pts.push([c[0] + Math.cos(a) * r * Math.cos(t), c[1] + Math.cos(a) * r * Math.sin(t), c[2] + Math.sin(a) * r]);
      }
      this.poly3(pts, true);
    }
    return this;
  }
  /** The stage floor: a faint grid every unit. */
  floor(x0 = -5, x1 = 5, y0 = -2, y1 = 3) {
    return this.faint(() => {
      for (let x = x0; x <= x1; x++) this.line3([x, y0, 0], [x, y1, 0]);
      for (let y = y0; y <= y1; y++) this.line3([x0, y, 0], [x1, y, 0]);
    }, 0.28);
  }
}

export type Drawing = (k: Ink) => void;

export function render(draw: Drawing): Stroke[] {
  const k = new Ink();
  draw(k);
  return k.strokes;
}
