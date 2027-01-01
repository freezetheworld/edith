"use client";

// The orb design engine: every agent in the app is an orb, never an emoji. An agent's design (its colours, how big its
// flow pattern is, how hard the liquid warps, how much it swirls and how strongly it layers into bands) comes from its
// name: the crew and Claude/EDITH have hand-tuned designs, anything else gets a stable one generated from the name, and a
// team member (arkhic-2) keeps its crew's design with its own seed, so it reads as a sibling.
//
// A living orb for each node on the canvas. Every orb on the page shares ONE WebGL context and ONE rAF loop: the shader
// draws each orb into a hidden GL canvas, which is then copied into that orb's own 2D canvas. Browsers cap a page at
// ~16 WebGL contexts, so one context per orb would break on a large crew; this costs one context however many agents.
//
// The orb's look follows the agent's status. Each status is a target (colours, energy, speed, ring, pulse); the loop
// eases the live uniforms toward it, so a status change is a visible transition rather than a cut.

import { useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

export type OrbStatus = "idle" | "running" | "thinking" | "waiting" | "stalled" | "done" | "failed";

type Rgb = [number, number, number];

const hex = (value: string): Rgb => {
  const n = Number.parseInt(value.replace("#", ""), 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
};

export type OrbDesign = {
  /** Deep, mid and highlight colours. */
  palette: [string, string, string];
  /** How large the flow pattern is: low = a few big currents, high = fine grain. */
  scale: number;
  /** How hard the liquid folds into itself. */
  warp: number;
  /** A spiral twist toward the core. */
  swirl: number;
  /** Strata through the liquid, like forged metal or agate. */
  bands: number;
};

/** Hand-tuned designs, so the crew is recognisable at a glance. */
const DESIGNS: Record<string, OrbDesign> = {
  claude: { palette: ["#1b5dff", "#02defc", "#c9d8ff"], scale: 1.4, warp: 1.4, swirl: 0, bands: 0 },
  edith: { palette: ["#0a0f2e", "#5b7cff", "#e6ecff"], scale: 1.2, warp: 1.1, swirl: 0.35, bands: 0.15 },
  arkhic: { palette: ["#b33a00", "#ff8a1f", "#ffe2b8"], scale: 1.3, warp: 1.0, swirl: 0, bands: 0.55 }, // the Builder: molten strata
  kritarch: { palette: ["#7a0049", "#fc0197", "#ffd1f3"], scale: 2.3, warp: 0.7, swirl: 0, bands: 0.25 }, // the Skeptic: fine, sharp grain
  morphe: { palette: ["#3b1a99", "#b06bff", "#ffd6fb"], scale: 1.1, warp: 2.6, swirl: 0.5, bands: 0 }, // the Shaper: ever-changing forms
  mythos: { palette: ["#120a3d", "#6d4bff", "#ffd36b"], scale: 0.9, warp: 1.6, swirl: 1.1, bands: 0 }, // the Dreamer: a nebula with gold
  kybernet: { palette: ["#0b3b8f", "#1fd1a5", "#d6fff2"], scale: 1.5, warp: 0.9, swirl: 0.3, bands: 0.3 }, // the Helmsman: steady currents
  argonaut: { palette: ["#00616f", "#02defc", "#eaffd2"], scale: 1.9, warp: 1.5, swirl: 0.15, bands: 0 }, // the Explorer: open sea
};

/** The crew's first names, so old missions' agents keep their successor's orb. */
const ALIASES: Record<string, string> = { forge: "arkhic", grit: "kritarch", muse: "morphe", nova: "mythos", pilot: "kybernet", scout: "argonaut" };

const SPARE: [string, string, string][] = [
  ["#0b5e7a", "#02defc", "#d7f7ff"],
  ["#2f6b00", "#7ffe00", "#eaffd2"],
  ["#6a1b7a", "#fe9efb", "#ffe3fd"],
  ["#8a3a00", "#fdf301", "#fff8c2"],
  ["#0f5132", "#22c55e", "#d4ffe3"],
  ["#5a0d14", "#ff5c6c", "#ffe0e3"],
];

export function orbSeed(id: string): number {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
  return (h >>> 0) % 1000;
}

/** The crew an id belongs to: "arkhic-2" and "forge" are both arkhic. */
function crewOf(id: string): string {
  const name = id.toLowerCase().trim();
  const base = name.replace(/-\d+$/, "");
  return ALIASES[base] ?? base;
}

/** An agent's design: hand-tuned for the crew, otherwise generated from its name (the same name, the same orb). */
export function orbDesign(id: string): OrbDesign {
  const crew = crewOf(id);
  const known = DESIGNS[crew];
  if (known) return known;
  const h = orbSeed(crew);
  const bit = (shift: number, range: number) => ((h >> shift) % range) / range;
  return {
    palette: SPARE[h % SPARE.length]!,
    scale: 0.9 + bit(1, 13) * 1.4,
    warp: 0.7 + bit(2, 11) * 1.9,
    swirl: bit(3, 7) > 0.55 ? bit(4, 9) : 0,
    bands: bit(5, 5) > 0.6 ? 0.2 + bit(6, 7) * 0.4 : 0,
  };
}

export function orbPalette(id: string): [string, string, string] {
  return orbDesign(id).palette;
}

type Target = { c1: Rgb; c2: Rgb; c3: Rgb; energy: number; speed: number; ring: number; pulse: number; light: number; grey: number };

function targetFor(status: OrbStatus, palette: [string, string, string]): Target {
  const [a, b, c] = palette.map(hex) as [Rgb, Rgb, Rgb];
  switch (status) {
    case "running":
      return { c1: a, c2: b, c3: c, energy: 1, speed: 1.15, ring: 0, pulse: 0, light: 1.12, grey: 0 };
    case "thinking":
      return { c1: a, c2: b, c3: c, energy: 0.55, speed: 0.7, ring: 1, pulse: 0, light: 1, grey: 0 };
    case "waiting":
      return { c1: hex("#f6a000"), c2: hex("#ffcc00"), c3: hex("#fff2b3"), energy: 0.5, speed: 0.5, ring: 0.7, pulse: 1, light: 1.05, grey: 0 };
    case "failed":
      return { c1: hex("#e2162a"), c2: hex("#ff5c6c"), c3: hex("#ffd0d5"), energy: 0.45, speed: 0.55, ring: 0, pulse: 0.6, light: 1, grey: 0 };
    case "done":
      return { c1: a, c2: hex("#22c55e"), c3: c, energy: 0.2, speed: 0.3, ring: 0, pulse: 0, light: 0.9, grey: 0.15 };
    case "stalled":
      return { c1: a, c2: b, c3: c, energy: 0.05, speed: 0.08, ring: 0, pulse: 0, light: 0.6, grey: 0.9 };
    default:
      // Idle keeps the agent's own colours, just calmer: greying them out turned every palette muddy brown.
      return { c1: a, c2: b, c3: c, energy: 0.12, speed: 0.22, ring: 0, pulse: 0, light: 0.85, grey: 0.08 };
  }
}

const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }`;

const FRAG = `
precision highp float;
uniform vec2 res;
uniform float t, seed, energy, speed, ring, pulse, light, grey, flash, scale, warp, swirl, bands;
uniform vec3 c1, c2, c3, fc;

float hash(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p){
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
}
float fbm(vec2 p){
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 5; i++) { v += a * noise(p); p = p * 2.03 + vec2(1.7, 9.2); a *= 0.5; }
  return v;
}

void main(){
  vec2 p = (gl_FragCoord.xy / res) * 2.0 - 1.0;
  float r = length(p);
  float tt = t * speed + seed;
  float breathe = pulse * (0.5 + 0.5 * sin(t * 2.6));
  float R = 0.70 + 0.025 * sin(tt * 1.7) * (0.3 + energy) + 0.03 * breathe;

  float edge = 1.5 / res.x;
  float inside = 1.0 - smoothstep(R - edge * 2.0, R, r);
  float rr = clamp(r / R, 0.0, 1.0);
  float z = sqrt(max(0.0, 1.0 - rr * rr));
  vec3 n = normalize(vec3(p / R, z + 0.0001));

  // Flowing liquid inside the sphere: domain-warped noise on the sphere's surface, drifting over time.
  // The design: a twist toward the core (swirl), the pattern's size (scale) and how hard it folds (warp).
  float tw = swirl * (1.0 - rr) * 2.4 + swirl * tt * 0.15;
  vec2 sp = mat2(cos(tw), -sin(tw), sin(tw), cos(tw)) * n.xy;
  vec2 q = sp * (scale + energy * 0.6) / (0.55 + z * 0.45) + vec2(seed * 0.37, seed * 0.11);
  vec2 w = vec2(fbm(q + vec2(tt * 0.31, -tt * 0.22)), fbm(q + vec2(-tt * 0.27, tt * 0.33) + 5.2));
  float f = fbm(q + w * (warp + energy * 1.6) + vec2(tt * 0.12));
  f = mix(f, 0.5 + 0.5 * sin(f * 18.0 + tt * 0.4), bands * 0.5);
  vec3 col = mix(c1, c2, smoothstep(0.25, 0.75, f));
  col = mix(col, c3, smoothstep(0.62, 0.95, w.y) * (0.35 + energy * 0.35));

  vec3 L = normalize(vec3(-0.45, 0.55, 0.75));
  float diff = 0.5 + 0.5 * dot(n, L);
  col *= mix(0.55, 1.15, diff);
  float fres = pow(1.0 - z, 2.2);
  col += fres * mix(c2, vec3(1.0), 0.35) * (0.45 + energy * 0.7);
  float spec = pow(max(0.0, dot(reflect(-L, n), vec3(0.0, 0.0, 1.0))), 28.0);
  col += spec * 0.55;

  float lum = dot(col, vec3(0.299, 0.587, 0.114));
  col = mix(col, vec3(lum) * 0.85, grey);
  col *= light;
  col = mix(col, fc, flash * 0.55);

  // Halo outside the sphere, stronger the busier the agent is.
  float out_ = max(0.0, r - R);
  float halo = exp(-out_ * (16.0 - energy * 6.0)) * (0.16 + energy * 0.42 + breathe * 0.35 + flash * 0.5) * (1.0 - inside);
  vec3 haloCol = mix(c2, fc, flash) * halo;

  // A comet circling the sphere while the agent is thinking or waiting.
  float ang = atan(p.y, p.x);
  float band = 1.0 - smoothstep(0.0, 0.022, abs(r - (R + 0.13)));
  float sweep = pow(fract((ang / 6.28318) - t * 0.45), 3.0);
  float ringV = ring * band * (0.18 + 0.82 * sweep);

  vec3 rgb = col * inside + haloCol + c3 * ringV;
  float a = clamp(inside + halo + ringV, 0.0, 1.0);
  gl_FragColor = vec4(rgb, a);
}`;

type Live = { c1: Rgb; c2: Rgb; c3: Rgb; energy: number; speed: number; ring: number; pulse: number; light: number; grey: number; flash: number; fc: Rgb };

type Entry = {
  canvas: HTMLCanvasElement;
  ctx: CanvasRenderingContext2D;
  seed: number;
  design: OrbDesign;
  /** Drawn once and when its status changes, never animated: small orbs in lists cost nothing per frame. */
  still: boolean;
  target: Target;
  live: Live;
  visible: boolean;
  clock: number;
  flashAt: number;
  flashColor: Rgb;
  dirty: boolean;
};

const GL_SIZE = 192;

class Engine {
  private gl: WebGLRenderingContext | null = null;
  private glCanvas: HTMLCanvasElement | null = null;
  private uniforms: Record<string, WebGLUniformLocation | null> = {};
  private entries = new Set<Entry>();
  private raf = 0;
  private last = 0;
  private broken = false;
  motion = true;

  private init(): boolean {
    if (this.gl) return true;
    if (this.broken) return false;
    const canvas = document.createElement("canvas");
    canvas.width = GL_SIZE;
    canvas.height = GL_SIZE;
    const gl = canvas.getContext("webgl", { premultipliedAlpha: false, alpha: true, antialias: false, preserveDrawingBuffer: true });
    if (!gl) {
      this.broken = true;
      return false;
    }
    const compile = (type: number, src: string) => {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, src);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) ?? "orb shader");
      return shader;
    };
    try {
      const program = gl.createProgram()!;
      gl.attachShader(program, compile(gl.VERTEX_SHADER, VERT));
      gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAG));
      gl.linkProgram(program);
      gl.useProgram(program);
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(program, "p");
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
      for (const name of ["res", "t", "seed", "energy", "speed", "ring", "pulse", "light", "grey", "flash", "scale", "warp", "swirl", "bands", "c1", "c2", "c3", "fc"]) {
        this.uniforms[name] = gl.getUniformLocation(program, name);
      }
      gl.viewport(0, 0, GL_SIZE, GL_SIZE);
      gl.uniform2f(this.uniforms.res!, GL_SIZE, GL_SIZE);
      gl.clearColor(0, 0, 0, 0);
    } catch (error) {
      console.warn("orb: WebGL shader failed, falling back to a still orb", error);
      this.broken = true;
      return false;
    }
    canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault();
      this.gl = null;
    });
    this.gl = gl;
    this.glCanvas = canvas;
    return true;
  }

  add(entry: Entry) {
    this.entries.add(entry);
    this.kick();
  }

  remove(entry: Entry) {
    this.entries.delete(entry);
  }

  kick() {
    if (this.raf) return;
    this.last = performance.now();
    this.raf = requestAnimationFrame(this.frame);
  }

  private frame = (at: number) => {
    this.raf = 0;
    const dt = Math.min(0.05, Math.max(0, (at - this.last) / 1000));
    this.last = at;
    const ready = this.init();
    let busy = false;
    for (const entry of this.entries) {
      if (!entry.visible) continue;
      const moves = this.motion && !entry.still;
      const settling = this.ease(entry, moves ? dt : 1);
      if (moves) entry.clock += dt;
      if (moves || settling || entry.dirty) {
        this.draw(entry, ready);
        entry.dirty = false;
      }
      busy ||= moves || settling;
    }
    if (busy && this.entries.size > 0) this.raf = requestAnimationFrame(this.frame);
  };

  /** Ease the live uniforms toward the status target. Returns true while it has not arrived. */
  private ease(entry: Entry, dt: number): boolean {
    const k = 1 - Math.exp(-dt * 4);
    const { live, target } = entry;
    let moving = false;
    const step = (from: number, to: number) => {
      const next = from + (to - from) * k;
      if (Math.abs(to - next) > 0.002) moving = true;
      return Math.abs(to - next) > 0.0005 ? next : to;
    };
    for (const key of ["c1", "c2", "c3"] as const) live[key] = live[key].map((v, i) => step(v, target[key][i]!)) as Rgb;
    live.energy = step(live.energy, target.energy);
    live.speed = step(live.speed, target.speed);
    live.ring = step(live.ring, target.ring);
    live.pulse = step(live.pulse, target.pulse);
    live.light = step(live.light, target.light);
    live.grey = step(live.grey, target.grey);
    const since = performance.now() - entry.flashAt;
    live.flash = since < 700 ? Math.max(0, 1 - since / 700) : 0;
    live.fc = entry.flashColor;
    return moving || live.flash > 0;
  }

  private draw(entry: Entry, ready: boolean) {
    const { ctx, canvas, live } = entry;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const gl = this.gl;
    if (!ready || !gl || !this.glCanvas) {
      this.still(entry);
      return;
    }
    const u = this.uniforms;
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform1f(u.t!, entry.clock);
    gl.uniform1f(u.seed!, entry.seed);
    gl.uniform1f(u.energy!, live.energy);
    gl.uniform1f(u.speed!, live.speed);
    gl.uniform1f(u.ring!, live.ring);
    gl.uniform1f(u.pulse!, live.pulse);
    gl.uniform1f(u.light!, live.light);
    gl.uniform1f(u.grey!, live.grey);
    gl.uniform1f(u.flash!, live.flash);
    gl.uniform1f(u.scale!, entry.design.scale);
    gl.uniform1f(u.warp!, entry.design.warp);
    gl.uniform1f(u.swirl!, entry.design.swirl);
    gl.uniform1f(u.bands!, entry.design.bands);
    gl.uniform3fv(u.c1!, live.c1);
    gl.uniform3fv(u.c2!, live.c2);
    gl.uniform3fv(u.c3!, live.c3);
    gl.uniform3fv(u.fc!, live.fc);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    ctx.drawImage(this.glCanvas, 0, 0, canvas.width, canvas.height);
  }

  /** No WebGL: a still radial gradient in the same colours. */
  private still({ ctx, canvas, live }: Entry) {
    const s = canvas.width;
    const css = (c: Rgb, a = 1) => `rgba(${Math.round(c[0] * 255)},${Math.round(c[1] * 255)},${Math.round(c[2] * 255)},${a})`;
    const g = ctx.createRadialGradient(s * 0.38, s * 0.36, s * 0.04, s / 2, s / 2, s * 0.36);
    g.addColorStop(0, css(live.c3));
    g.addColorStop(0.5, css(live.c2));
    g.addColorStop(1, css(live.c1));
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(s / 2, s / 2, s * 0.35, 0, Math.PI * 2);
    ctx.fill();
  }
}

let engine: Engine | null = null;
const getEngine = () => (engine ??= new Engine());

/** Motion Off or reduced motion: orbs stop flowing but still ease to a new status. */
export function setOrbMotion(on: boolean) {
  const e = getEngine();
  e.motion = on;
  e.kick();
}

type Props = {
  /** The agent id or name: picks its design and a stable seed for the flow pattern. */
  id: string;
  status?: OrbStatus;
  /** Draw once, do not animate (lists, chips, tables). */
  still?: boolean;
  /** Diameter in CSS px. */
  size: number;
  /** Bump this to flash the orb (a tool call); `flashTone` picks brand or red. */
  flashKey?: number;
  flashTone?: "ok" | "bad";
  className?: string;
};

export function Orb({ id, status = "idle", size, still = false, flashKey, flashTone = "ok", className }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);
  const entryRef = useRef<Entry | null>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    // The orb is drawn larger than the box so its halo can spill past the card's edge without clipping.
    canvas.width = Math.round(size * 1.6 * dpr);
    canvas.height = canvas.width;
    const design = orbDesign(id);
    const target = targetFor(status, design.palette);
    const entry: Entry = {
      canvas,
      ctx,
      seed: orbSeed(id.toLowerCase()),
      design,
      still,
      target,
      live: { ...target, c1: [...target.c1], c2: [...target.c2], c3: [...target.c3], flash: 0, fc: [0, 0, 0] },
      visible: true,
      clock: still ? orbSeed(id) / 50 : Math.random() * 20,
      flashAt: 0,
      flashColor: hex("#ffffff"),
      dirty: true,
    };
    entryRef.current = entry;
    const e = getEngine();
    e.add(entry);
    const observer = new IntersectionObserver(([hit]) => {
      entry.visible = Boolean(hit?.isIntersecting);
      if (entry.visible) {
        entry.dirty = true;
        e.kick();
      }
    });
    observer.observe(canvas);
    return () => {
      observer.disconnect();
      e.remove(entry);
      entryRef.current = null;
    };
    // The palette and size are fixed per mount; status changes go through the effect below so they ease.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, size, still]);

  useEffect(() => {
    const entry = entryRef.current;
    if (!entry) return;
    entry.target = targetFor(status, orbPalette(id));
    entry.dirty = true;
    getEngine().kick();
  }, [status, id]);

  useEffect(() => {
    const entry = entryRef.current;
    if (!entry || !flashKey) return;
    entry.flashAt = performance.now();
    entry.flashColor = flashTone === "bad" ? hex("#ff2a3d") : hex("#ffffff");
    getEngine().kick();
  }, [flashKey, flashTone]);

  return (
    <span aria-hidden="true" className={cn("relative inline-block shrink-0", className)} style={{ width: size, height: size }}>
      <canvas
        className="pointer-events-none absolute"
        ref={ref}
        style={{ width: size * 1.6, height: size * 1.6, left: -size * 0.3, top: -size * 0.3 }}
      />
    </span>
  );
}
