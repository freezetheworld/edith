"use client";

// The /claude canvas: Claude on the left, one node per crew member on a fan, handoff edges between them. One SVG for the
// edges, dots and chips; nodes are HTML inside one transformed div, so text stays crisp at any zoom. One rAF loop drives
// every moving thing (§8.4, §15.2). Motion Off or reduced motion stops the loop, the dots and the tweens.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MaximizeIcon, MinusIcon, PlusIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { AgentNode } from "./agent-node";
import { type DesignNodeData, DesignNode, placeDesign } from "./design-node";
import { Edges } from "./edges";
import type { ClaudeSubagent } from "@/lib/claude";
import { LEAD_ID, layout, PAD } from "./fan.ts";
import { LeadNode } from "./lead-node";
import { setOrbMotion } from "@/components/orb";
import "./nodes.css";
import { placeSubagents, SubagentNode } from "./subagent-node";
import type { ViewportData } from "./types.ts";

const MIN_ZOOM = 0.3;
const MAX_ZOOM = 2;
const GLIDE_MS = 560;
const OWNER_QUIET_MS = 20_000; // auto-fit waits this long after the owner last panned or zoomed (§8.3)

const clamp = (n: number, min: number, max: number) => Math.min(max, Math.max(min, n));

/** Motion is on unless the owner chose Off or the system asks for reduced motion. Listens to both. */
function useMotion(): boolean {
  const [on, setOn] = useState(true);
  useEffect(() => {
    const root = document.documentElement;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setOn(!reduce.matches && root.dataset.motionLevel !== "off");
    sync();
    reduce.addEventListener("change", sync);
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["data-motion-level"] });
    return () => {
      reduce.removeEventListener("change", sync);
      observer.disconnect();
    };
  }, []);
  return on;
}

type Props = {
  data: ViewportData;
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** A ticket opened from the dock or the URL: its handoff edges grow stronger. */
  ticket?: string | null;
  /** Agents that worked on the open ticket; every other node dims while it is selected. */
  highlight?: ReadonlySet<string> | null;
  /** A handoff label or a travelling ticket chip was clicked. */
  onTicket?: (key: string) => void;
  demo?: boolean;
  /** Claude's own sub-agents in the current lead turn (useLeadSubagents); drawn as small chips left of the lead. */
  subagents?: readonly ClaudeSubagent[];
  /** The mission's Design node (reference images only Claude sees), right of the lead; null when it is not in the mission. */
  design?: { data: DesignNodeData; onFiles: (files: File[]) => void; onConnect: (connected: boolean) => void } | null;
  className?: string;
};

const NO_SUBAGENTS: readonly ClaudeSubagent[] = [];

export function Canvas({ data, selected, onSelect, ticket, highlight, onTicket, demo, subagents = NO_SUBAGENTS, design = null, className }: Props) {
  const motion = useMotion();
  // The crew fan first, then Claude's own sub-agents on the lead's left; the whole board shifts right/down if they
  // reach past its padding, so the fan's slots keep their relative places and the fit still covers everything.
  const hasDesign = design !== null;
  const { board: placedBoard, subBoxes, shift } = useMemo(() => {
    const base = layout(data.agents, data.handoffs);
    const leadBox = base.nodes.find((node) => node.kind === "lead");
    if (!leadBox || subagents.length === 0) return { board: base, subBoxes: [], shift: { x: 0, y: 0 } };
    const placed = placeSubagents(leadBox, subagents);
    const dx = Math.max(0, PAD - placed.left);
    const dy = Math.max(0, PAD - placed.top);
    return {
      board: {
        ...base,
        nodes: base.nodes.map((node) => ({ ...node, x: node.x + dx, y: node.y + dy })),
        width: base.width + dx,
        height: Math.max(base.height + dy, placed.bottom + dy + PAD),
      },
      subBoxes: placed.boxes.map((box) => ({ ...box, x: box.x + dx, y: box.y + dy })),
      shift: { x: dx, y: dy },
    };
  }, [data.agents, data.handoffs, subagents]);
  // The Design node sits right of the lead; the board widens to hold it, so Fit still covers everything.
  const { board, designBox } = useMemo(() => {
    const leadBox = placedBoard.nodes.find((node) => node.kind === "lead");
    if (!hasDesign || !leadBox) return { board: placedBoard, designBox: null };
    const box = placeDesign(leadBox);
    return { board: { ...placedBoard, width: Math.max(placedBoard.width, box.x + box.w + PAD) }, designBox: box };
  }, [placedBoard, hasDesign]);
  const container = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [now, setNow] = useState(0);
  const interactedAt = useRef(-Infinity); // never touched yet: a fresh page is free to fit
  const fittedCount = useRef(-1);
  // Fit and the zoom buttons glide; drag and wheel follow the pointer at once.
  const [glide, setGlide] = useState(false);
  const glideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const glideTo = useCallback((next: { x: number; y: number; k: number }) => {
    setGlide(true);
    setView(next);
    if (glideTimer.current) clearTimeout(glideTimer.current);
    glideTimer.current = setTimeout(() => setGlide(false), GLIDE_MS);
  }, []);

  // When sub-agents widen the board, pan by the same amount so the fan stays where it is on screen (nodes never jump).
  const [lastShift, setLastShift] = useState(shift);
  if (lastShift.x !== shift.x || lastShift.y !== shift.y) {
    setLastShift(shift);
    setView((current) => ({ ...current, x: current.x - (shift.x - lastShift.x) * current.k, y: current.y - (shift.y - lastShift.y) * current.k }));
  }

  const raf = useRef(0);
  const until = useRef(0);
  const motionRef = useRef(motion);
  const frameRef = useRef<() => void>(() => {});

  const frame = useCallback(() => {
    const at = Date.now(); // the bus and the demo stamp pulses in wall-clock ms; `now` must use the same clock
    setNow(at);
    if (motionRef.current && performance.now() < until.current) raf.current = requestAnimationFrame(frameRef.current);
    else raf.current = 0;
  }, []);
  useEffect(() => {
    frameRef.current = frame;
  }, [frame]);

  const wake = useCallback((ms: number) => {
    if (!motionRef.current) return;
    until.current = Math.max(until.current, performance.now() + ms);
    if (!raf.current) raf.current = requestAnimationFrame(frameRef.current);
  }, []);

  // Motion Off stops the loop at once; the next render shows the real positions and numbers.
  useEffect(() => {
    motionRef.current = motion;
    setOrbMotion(motion);
    if (motion) return;
    cancelAnimationFrame(raf.current);
    raf.current = 0;
  }, [motion]);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  const fit = useCallback(() => {
    const el = container.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    // Leave room at the bottom for the legend and zoom controls.
    const k = clamp(Math.min((rect.width - 48) / board.width, (rect.height - 88) / board.height), MIN_ZOOM, 1);
    glideTo({ k, x: (rect.width - board.width * k) / 2, y: Math.max(8, (rect.height - 40 - board.height * k) / 2) });
  }, [board.width, board.height, glideTo]);

  // First open and every new agent: fit again, unless the owner has panned or zoomed in the last 20 s.
  useEffect(() => {
    if (fittedCount.current === data.agents.length) return;
    if (fittedCount.current === -1 || performance.now() - interactedAt.current > OWNER_QUIET_MS) fit();
    fittedCount.current = data.agents.length;
  }, [data.agents.length, fit]);

  // A resize of the canvas itself (the window, the dock growing, the first layout settling after the first fit) keeps a
  // fitted board fitted; one the owner moved stays where it was put.
  useEffect(() => {
    const el = container.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      if (performance.now() - interactedAt.current > OWNER_QUIET_MS) fit();
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [fit]);

  // New agents are stamped by the CSS spawn animation on their node and their lead edge; nothing to time by hand.
  const pulseTail = data.pulses.at(-1)?.at ?? 0;
  const moveTail = data.moves.at(-1)?.at ?? 0;
  const numbers = data.agents.map((agent) => `${agent.tokens.prompt}:${agent.tokens.completion}:${agent.costUsd}:${agent.tickets.total}`).join("|");
  useEffect(() => {
    if (pulseTail) wake(1000);
  }, [pulseTail, wake]);
  useEffect(() => {
    if (moveTail) wake(1600);
  }, [moveTail, wake]);
  useEffect(() => {
    wake(500);
  }, [numbers, wake]);

  // Wheel zoom, centred on the pointer, clamped 0.3–2. Native so the page does not scroll under the canvas.
  useEffect(() => {
    const el = container.current;
    if (!el) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      interactedAt.current = performance.now();
      const rect = el.getBoundingClientRect();
      const px = event.clientX - rect.left;
      const py = event.clientY - rect.top;
      setView((current) => {
        const k = clamp(current.k * Math.exp(-event.deltaY * 0.0015), MIN_ZOOM, MAX_ZOOM);
        const ratio = k / current.k;
        return { k, x: px - (px - current.x) * ratio, y: py - (py - current.y) * ratio };
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const zoomBy = (factor: number) => {
    const el = container.current;
    if (!el) return;
    interactedAt.current = performance.now();
    const rect = el.getBoundingClientRect();
    const px = rect.width / 2;
    const py = rect.height / 2;
    const k = clamp(view.k * factor, MIN_ZOOM, MAX_ZOOM);
    const ratio = k / view.k;
    glideTo({ k, x: px - (px - view.x) * ratio, y: py - (py - view.y) * ratio });
  };

  const drag = useRef<{ id: number; sx: number; sy: number; vx: number; vy: number; moved: boolean } | null>(null);
  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || (event.target as HTMLElement).closest("[data-node]")) return;
    drag.current = { id: event.pointerId, sx: event.clientX, sy: event.clientY, vx: view.x, vy: view.y, moved: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const started = drag.current;
    if (!started || started.id !== event.pointerId) return;
    const dx = event.clientX - started.sx;
    const dy = event.clientY - started.sy;
    if (Math.abs(dx) + Math.abs(dy) > 3) {
      started.moved = true;
      interactedAt.current = performance.now();
    }
    setView((current) => ({ ...current, x: started.vx + dx, y: started.vy + dy }));
  };
  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    const started = drag.current;
    if (!started || started.id !== event.pointerId) return;
    drag.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    if (!started.moved) onSelect(null);
  };

  const nudge = (dx: number, dy: number) => {
    const current = board.nodes.find((node) => node.id === selected);
    if (!current) {
      onSelect(LEAD_ID);
      return;
    }
    const cx = current.x + current.w / 2;
    const cy = current.y + current.h / 2;
    let best: { id: string; score: number } | null = null;
    for (const node of board.nodes) {
      if (node.id === current.id) continue;
      const vx = node.x + node.w / 2 - cx;
      const vy = node.y + node.h / 2 - cy;
      const along = vx * dx + vy * dy;
      if (along <= 8) continue;
      const across = Math.abs(vx * dy - vy * dx);
      const score = across * 2 + Math.hypot(vx, vy) * 0.15;
      if (!best || score < best.score) best = { id: node.id, score };
    }
    if (best) onSelect(best.id);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      onSelect(null);
      return;
    }
    if (event.key === "f" || event.key === "F") {
      event.preventDefault();
      fit();
      return;
    }
    const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key as "ArrowLeft"];
    if (!dir) return;
    event.preventDefault();
    nudge(dir[0]!, dir[1]!);
  };

  const lead = board.nodes.find((node) => node.kind === "lead");
  // Every agent with a running attempt: its lead edge carries a flowing light.
  const glow = useMemo(() => new Set<string>(data.agents.filter((agent) => agent.running.length > 0).map((agent) => agent.id)), [data.agents]);

  // The newest tool call per agent: its timestamp flashes that agent's orb once.
  const latestPulse = useMemo(() => {
    const out = new Map<string, { at: number; ok: boolean }>();
    for (const pulse of data.pulses) {
      const have = out.get(pulse.agent);
      if (!have || pulse.at > have.at) out.set(pulse.agent, { at: pulse.at, ok: pulse.ok });
    }
    return out;
  }, [data.pulses]);

  const grid = 24 * view.k;
  const glideCss = `${GLIDE_MS}ms var(--motion-ease)`;

  return (
    <div
      aria-label="Claude's mission canvas. Drag to pan, scroll to zoom. F fits the board; the arrow keys move the selection."
      className={cn("claude-canvas relative h-full w-full cursor-grab touch-none overflow-hidden outline-none active:cursor-grabbing focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring", className)}
      onDoubleClick={(event) => {
        if (!(event.target as HTMLElement).closest("[data-node], button")) fit();
      }}
      onKeyDown={onKeyDown}
      onPointerCancel={onPointerUp}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      ref={container}
      role="application"
      tabIndex={0}
    >
      <style>{`
        @keyframes orchestra-spawn {
          from { opacity: 0; transform: translate(var(--orchestra-from-x, 0px), var(--orchestra-from-y, 0px)) scale(0.5); }
        }
        @keyframes orchestra-draw { from { stroke-dashoffset: 1; } }
        @keyframes edge-flow { to { stroke-dashoffset: -56; } }
        .orchestra-spawn { animation: orchestra-spawn 700ms cubic-bezier(0.22, 1.25, 0.36, 1); }
        .orchestra-draw { stroke-dasharray: 1; animation: orchestra-draw 900ms var(--motion-ease) 100ms backwards; }
        .edge-flow { animation: edge-flow 1.4s linear infinite; }
        html[data-motion-level="off"] .orchestra-spawn,
        html[data-motion-level="off"] .orchestra-draw,
        html[data-motion-level="off"] .edge-flow { animation: none; }
        @media (prefers-reduced-motion: reduce) {
          .orchestra-spawn, .orchestra-draw, .edge-flow { animation: none; }
        }
      `}</style>
      <div
        aria-hidden="true"
        className="canvas-grid pointer-events-none absolute inset-0"
        style={{
          backgroundSize: `${grid}px ${grid}px`,
          backgroundPosition: `${view.x}px ${view.y}px`,
          transition: glide ? `background-position ${glideCss}, background-size ${glideCss}` : undefined,
        }}
      />
      <div
        className="absolute left-0 top-0"
        style={{
          width: board.width,
          height: board.height,
          transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})`,
          transformOrigin: "0 0",
          transition: glide ? `transform ${glideCss}` : undefined,
        }}
      >
        <Edges board={board} glow={glow} highlight={highlight} motion={motion} moves={data.moves} now={now} onTicket={onTicket} pulses={data.pulses} ticket={ticket} />
        {lead && <LeadNode lead={data.lead} motion={motion} node={lead} onSelect={() => onSelect(LEAD_ID)} selected={selected === LEAD_ID} />}
        {data.agents.map((agent) => {
          const node = board.nodes.find((item) => item.id === agent.id);
          if (!node || !lead) return null;
          return (
            <AgentNode
              agent={agent}
              dimmed={Boolean(highlight && !highlight.has(agent.id))}
              pulse={motion ? latestPulse.get(agent.id) ?? null : null}
              highlighted={Boolean(highlight?.has(agent.id))}
              key={agent.id}
              lead={lead}
              motion={motion}
              node={node}
              now={now}
              onSelect={() => onSelect(agent.id)}
              selected={selected === agent.id}
            />
          );
        })}
        {lead && design && designBox && (
          <DesignNode
            box={designBox}
            data={design.data}
            lead={lead}
            motion={motion}
            onConnect={design.onConnect}
            onFiles={design.onFiles}
            onSelect={() => onSelect("design")}
            selected={selected === "design"}
          />
        )}
        {lead &&
          subagents.map((agent, index) => {
            const box = subBoxes[index];
            return box ? <SubagentNode agent={agent} box={box} key={agent.id} lead={lead} motion={motion} /> : null;
          })}
        {data.agents.length === 0 && lead && (
          <p
            className="pointer-events-none absolute flex w-[240px] flex-col items-center gap-2 rounded-[20px] border border-dashed border-[var(--node-edge-hover)] px-4 py-5 text-center text-xs text-muted-foreground"
            style={{ left: lead.x + lead.w / 2 - 120, top: lead.y + lead.h + 64 }}
          >
            <span aria-hidden="true" className="size-10 rounded-full border border-dashed border-[var(--node-edge-hover)]" />
            No crew yet. When Claude hands out its first ticket, the agent appears here.
          </p>
        )}
      </div>

      {demo && (
        <span className="hud pointer-events-none absolute end-4 top-4 rounded-full px-2.5 py-1 text-[11px] text-muted-foreground">Demo feed</span>
      )}


      <div
        className="hud absolute bottom-4 end-4 flex items-center gap-0.5 rounded-xl p-1"
        onDoubleClick={(event) => event.stopPropagation()}
        onPointerDown={(event) => event.stopPropagation()}
      >
        <button aria-label="Zoom out" className="hud-btn" onClick={() => zoomBy(1 / 1.25)} type="button">
          <MinusIcon className="size-3.5" />
        </button>
        <span className="w-10 text-center text-[11px] text-muted-foreground tabular-nums">{Math.round(view.k * 100)}%</span>
        <button aria-label="Zoom in" className="hud-btn" onClick={() => zoomBy(1.25)} type="button">
          <PlusIcon className="size-3.5" />
        </button>
        <span aria-hidden="true" className="mx-0.5 h-4 w-px bg-[var(--node-edge)]" />
        <button className="hud-btn gap-1.5 px-2" onClick={fit} title="Fit the board (F)" type="button">
          <MaximizeIcon className="size-3.5" />
          <span className="text-[11px]">Fit</span>
        </button>
      </div>
    </div>
  );
}
