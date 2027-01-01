// Live mission frames (backend: features/orchestra/events.py, "mission frames"). The page loads one snapshot of a
// mission (GET /orchestra/missions/{id}/snapshot) and then applies the frames the stream sends while it watches that
// mission: each frame holds only the rows that changed. Pure: no React, no fetch, type-only imports, so the store and
// node's test runner can use it. Rows that did not change keep their identity, so a memoised node does not re-render.

import type { LeadNote } from "./claude";
import type { BoardCard, MissionAgentsDto, MissionDetail, TeamRow, Waiting } from "./orchestra";

export type MissionParts = {
  detail: MissionDetail | null;
  board: BoardCard[] | null;
  agents: MissionAgentsDto | null;
  waiting: Waiting | null;
  team: TeamRow[] | null;
  notes: LeadNote[] | null;
};

export type MissionLive = MissionParts & {
  /** The last frame applied; a frame is applied only when it is newer. */
  seq: number;
  /** A frame was missed (seq gap) or the stream reconnected: the page reads a fresh snapshot. */
  stale: boolean;
  /** A snapshot is on its way: frames that arrive meanwhile are kept and replayed on top of it. */
  loading: boolean;
  buffer: Frame[];
  /** No snapshot has arrived yet: the parts are empty placeholders. */
  ready: boolean;
};

export type PartName = keyof MissionParts;
export const PART_NAMES: readonly PartName[] = ["detail", "board", "agents", "waiting", "team", "notes"];

/** The same table as the backend's events.KEYS: null = replaced whole; a string = rows keyed by that field; an object =
 * named list fields of keyed rows, other fields replaced. */
export const KEYS: Record<PartName, null | string | Record<string, string>> = {
  detail: { tasks: "id", tickets: "key" },
  board: "id",
  agents: { agents: "agent" },
  waiting: null,
  team: "name",
  notes: "id",
};

type Row = Record<string, unknown>;
type ListDiff = { replace?: Row[]; upsert?: Row[]; remove?: unknown[]; order?: unknown[] };
export type PartDiff = { replace?: unknown; set?: Row; lists?: Record<string, ListDiff>; upsert?: Row[]; remove?: unknown[]; order?: unknown[] };
export type Frame = { seq: number; parts: Partial<Record<PartName, PartDiff>> };

function applyList(old: Row[] | null | undefined, d: ListDiff, key: string): Row[] {
  if (d.replace) return d.replace;
  const rows = old ?? [];
  const byKey = new Map<unknown, Row>(rows.map((row) => [row[key], row]));
  for (const row of d.upsert ?? []) byKey.set(row[key], row);
  for (const gone of d.remove ?? []) byKey.delete(gone);
  const order = d.order ?? [...rows.map((row) => row[key]), ...(d.upsert ?? []).map((row) => row[key]).filter((k) => !rows.some((row) => row[key] === k))];
  const out: Row[] = [];
  for (const k of order) {
    const row = byKey.get(k);
    if (row) out.push(row);
  }
  return out;
}

/** One part after one diff. Unchanged rows and fields are the same objects as before. */
export function applyPart(old: unknown, d: PartDiff, spec: null | string | Record<string, string>): unknown {
  if ("replace" in d) return d.replace;
  if (spec === null) return old;
  if (typeof spec === "string") return applyList(old as Row[] | null, d as ListDiff, spec);
  const base = (old ?? {}) as Row;
  const next: Row = { ...base, ...(d.set ?? {}) };
  for (const [field, listDiff] of Object.entries(d.lists ?? {})) next[field] = applyList(base[field] as Row[] | undefined, listDiff, spec[field] ?? "id");
  return next;
}

const EMPTY_PARTS: MissionParts = { detail: null, board: null, agents: null, waiting: null, team: null, notes: null };
const MAX_BUFFER = 200;

/** Rows from a frame onto the mission. A gap (a frame missed) marks it stale but still applies the rows (they are
 * whole rows, never a field-level patch), so the screen moves on while the snapshot reloads. */
function apply(live: MissionLive, frame: Frame): MissionLive {
  if (frame.seq <= live.seq) return live;
  const next: MissionLive = { ...live, seq: frame.seq, stale: live.stale || (live.ready && frame.seq > live.seq + 1) };
  for (const name of PART_NAMES) {
    const d = frame.parts[name];
    if (d) (next as Record<PartName, unknown>)[name] = applyPart(live[name], d, KEYS[name]);
  }
  return next;
}

/** A snapshot was asked for. */
export function beginLoad(live: MissionLive | undefined): MissionLive {
  return live ? { ...live, loading: true, buffer: [] } : { ...EMPTY_PARTS, seq: 0, stale: false, loading: true, buffer: [], ready: false };
}

/** A frame arrived. Before the first snapshot only the buffer keeps it; while a snapshot loads it is applied and kept. */
export function frameArrived(live: MissionLive | undefined, frame: Frame): MissionLive | undefined {
  if (!live) return live; // nobody asked for this mission
  const buffer = live.loading ? [...live.buffer, frame].slice(-MAX_BUFFER) : live.buffer;
  if (!live.ready) return { ...live, buffer };
  return { ...apply(live, frame), buffer };
}

/** The snapshot arrived: it becomes the base, and the frames that came while it loaded and are newer go on top. */
export function snapshotArrived(live: MissionLive | undefined, snapshot: MissionParts & { seq: number }): MissionLive {
  let next: MissionLive = {
    ...EMPTY_PARTS,
    seq: snapshot.seq,
    stale: false,
    loading: false,
    buffer: [],
    ready: true,
    detail: snapshot.detail ?? null,
    board: snapshot.board ?? null,
    agents: snapshot.agents ?? null,
    waiting: snapshot.waiting ?? null,
    team: snapshot.team ?? null,
    notes: snapshot.notes ?? null,
  };
  for (const frame of (live?.buffer ?? []).toSorted((a, b) => a.seq - b.seq)) next = { ...apply(next, frame), stale: false };
  return next;
}

/** The snapshot could not be read: stop waiting, and try again when the page next asks. */
export function loadFailed(live: MissionLive | undefined): MissionLive | undefined {
  return live ? { ...live, loading: false, stale: true } : live;
}
