"use client";

import { type Dispatch, type SetStateAction, useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";

const inflight = new Map<string, Promise<unknown>>();

function request<T>(path: string, fresh: boolean): Promise<T> {
  const pending = inflight.get(path) as Promise<T> | undefined;
  if (pending && !fresh) return pending;
  const next: Promise<T> = api<T>(path).finally(() => {
    if (inflight.get(path) === next) inflight.delete(path);
  });
  inflight.set(path, next);
  return next;
}

export function usePageVisible() {
  const [visible, setVisible] = useState(() => typeof document === "undefined" || document.visibilityState !== "hidden");
  useEffect(() => {
    const update = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return visible;
}

export function useApi<T>(path: string | null, options: { pollMs?: number; poll?: (data: T) => boolean; live?: number | string } = {}) {
  const [data, setState] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadedPath, setLoadedPath] = useState<string | null>(null);
  const [settled, setSettled] = useState(0);
  const latest = useRef(0);
  const visible = usePageVisible();

  const load = useCallback(async (fresh: boolean) => {
    if (!path) return;
    const ticket = ++latest.current;
    try {
      const result = await request<T>(path, fresh);
      if (ticket !== latest.current) return;
      setState(result);
      setError(null);
      setLoadedPath(path);
    } catch (failure) {
      if (ticket !== latest.current) return;
      setError(failure instanceof Error ? failure.message : "Could not load.");
    } finally {
      if (ticket === latest.current) setSettled((count) => count + 1);
    }
  }, [path]);
  const reload = useCallback(() => load(true), [load]);
  const refresh = useCallback(() => load(false), [load]);

  const setData: Dispatch<SetStateAction<T | null>> = useCallback((next) => {
    latest.current++;
    setState(next);
  }, []);

  useEffect(() => {
    const first = setTimeout(refresh, 0);
    return () => clearTimeout(first);
  }, [refresh]);

  const { pollMs } = options;
  const current = loadedPath === path ? data : null;
  const polling = Boolean(pollMs) && (current !== null ? !options.poll || options.poll(current) : error !== null);
  useEffect(() => {
    if (!polling || !visible) return;
    const timer = setTimeout(refresh, pollMs);
    return () => clearTimeout(timer);
  }, [polling, visible, pollMs, settled, data, refresh]);

  const wasHidden = useRef(false);
  useEffect(() => {
    if (!visible) {
      wasHidden.current = true;
      return;
    }
    if (!wasHidden.current || !pollMs) return;
    wasHidden.current = false;
    const now = setTimeout(refresh, 0);
    return () => clearTimeout(now);
  }, [visible, pollMs, refresh]);

  // A live revision reloads the moment the agent records something new, instead of waiting for the next poll.
  const live = options.live;
  const seenLive = useRef(live);
  useEffect(() => {
    if (live === undefined || seenLive.current === live) return;
    seenLive.current = live;
    if (!visible) return;
    const now = setTimeout(refresh, 250); // a burst of steps becomes one reload
    return () => clearTimeout(now);
  }, [live, visible, refresh]);

  return { data: current, error, reload, setData, loading: current === null && error === null };
}
