"use client";

// The in-app browser. The backend runs one real browser with tabs (it keeps your sign-ins); this draws the tab you are
// viewing and, when you take control, sends your clicks, typing and scrolling back. The strip above the page lists every
// tab: click one to look at it, mark one for the agent to use, close it, or open a new one. Looking never starts the
// browser, and nothing here ever opens a window on your desktop.

import { GlobeIcon, HandIcon, Loader2Icon, LockIcon, Maximize2Icon, Minimize2Icon, MousePointer2Icon, PlayIcon, PlusIcon, XIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { fail } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { sameOriginWs } from "@/lib/endpoints";
import { cn } from "@/lib/utils";

export type BrowserTab = { id: string; url: string; title: string; icon: string; loading: boolean; agent: boolean; viewing: boolean; opener: string | null; chat: number | null };

type Meta = { url: string; title: string; tab: string | null; cursor: { x: number; y: number; kind: string; t: number } | null };

const hostOf = (url: string) => {
  try {
    return new URL(url).host || url;
  } catch {
    return url;
  }
};

/** `bare`: inside a side panel, which brings its own title, close button, edges and divider, so no card of its own. */
export function BrowserStage({ agentBusy, bare, className, expanded, onClose, onExpand, sessionId }: { agentBusy: boolean; bare?: boolean; className?: string; expanded?: boolean; onClose?: () => void; onExpand?: () => void; sessionId?: number | null }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const socket = useRef<WebSocket | null>(null);
  const [meta, setMeta] = useState<Meta>({ url: "", title: "", tab: null, cursor: null });
  const [tabs, setTabs] = useState<BrowserTab[]>([]);
  const [idle, setIdle] = useState(false);
  const [starting, setStarting] = useState(false);
  const [online, setOnline] = useState(false);
  const [trouble, setTrouble] = useState<string | null>(null); // why the live view cannot connect, once it has failed a couple of times
  const reconnect = useRef<() => void>(() => undefined);
  const [control, setControl] = useState(false);
  const [address, setAddress] = useState("");
  const editing = useRef(false);

  useEffect(() => {
    let closed = false;
    let retry: ReturnType<typeof setTimeout>;
    let failures = 0;
    const connect = () => {
      clearTimeout(retry);
      let opened = false;
      const ws = new WebSocket(sameOriginWs("/api/v1/browser/stream"));
      ws.binaryType = "blob";
      socket.current = ws;
      ws.onopen = () => {
        opened = true;
        failures = 0;
        setTrouble(null);
        setOnline(true);
        fit();
        if (document.visibilityState === "hidden") ws.send(JSON.stringify({ type: "pause" }));
      };
      ws.onclose = (event) => {
        setOnline(false);
        setControl(false);
        if (closed) return;
        if (!opened) {
          failures += 1;
          if (failures >= 2) {
            setTrouble(
              event.code === 4403
                ? "The backend refused this page's address, so it will not stream the browser to it."
                : event.code === 4401
                  ? "The backend needs its access token, which this page did not send."
                  : "Could not reach the backend's live view. Is the backend running?",
            );
          }
        }
        retry = setTimeout(connect, Math.min(1000 * 2 ** failures, 10_000));
      };
      // Frames decode asynchronously: only the newest one is painted, and one still decoding when a newer one arrives is dropped,
      // so a slow decode can never paint an older frame over a newer one.
      let latestFrame = 0;
      let decoding = false;
      let pending: Blob | null = null;
      const paint = async (blob: Blob, ticket: number) => {
        decoding = true;
        try {
          const bitmap = await createImageBitmap(blob);
          const el = canvas.current;
          if (el && ticket === latestFrame) {
            if (el.width !== bitmap.width) el.width = bitmap.width; // resizing clears and reallocates the canvas: only on a real change
            if (el.height !== bitmap.height) el.height = bitmap.height;
            el.getContext("2d")?.drawImage(bitmap, 0, 0);
          }
          bitmap.close();
        } catch {
          /* a broken frame is skipped; the next one replaces it */
        } finally {
          decoding = false;
          if (pending) {
            const next = pending;
            pending = null;
            void paint(next, latestFrame);
          }
        }
      };
      ws.onmessage = (event) => {
        if (typeof event.data === "string") {
          let data: Record<string, unknown>;
          try {
            data = JSON.parse(event.data) as Record<string, unknown>;
          } catch {
            return;
          }
          if ("tabs" in data) {
            setTabs(data.tabs as BrowserTab[]);
            return;
          }
          if ("error" in data) {
            fail(new Error(String(data.error)), "The browser did not take that"); // one input failed; control stays yours
            return;
          }
          if (data.idle) {
            setIdle(true);
            setStarting(false);
            return;
          }
          const next = data as unknown as Meta;
          setIdle(false);
          setStarting(false);
          setMeta(next);
          if (!editing.current) setAddress(next.url);
          return;
        }
        latestFrame += 1;
        if (decoding) pending = event.data as Blob; // keep only the newest frame waiting
        else void paint(event.data as Blob, latestFrame);
      };
    };
    // Ask the backend to make the page exactly as big as this panel, so nothing is letterboxed or shrunk.
    let timer: ReturnType<typeof setTimeout>;
    function fit() {
      const box = frame.current?.getBoundingClientRect();
      if (!box || socket.current?.readyState !== WebSocket.OPEN) return;
      socket.current.send(JSON.stringify({ type: "viewport", w: Math.round(box.width), h: Math.round(box.height) }));
    }
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(fit, 250);
    });
    if (frame.current) observer.observe(frame.current);
    // A dashboard tab nobody is looking at asks for no screenshots at all.
    const onVisibility = () => {
      if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(JSON.stringify({ type: document.visibilityState === "hidden" ? "pause" : "resume" }));
    };
    document.addEventListener("visibilitychange", onVisibility);
    reconnect.current = connect;
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      clearTimeout(timer);
      observer.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      socket.current?.close();
    };
  }, []);

  const send = useCallback((message: Record<string, unknown>) => {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(JSON.stringify(message));
  }, []);

  const toggleControl = () => {
    const next = !control;
    setControl(next);
    send({ type: "control", on: next });
    if (next) canvas.current?.focus();
  };

  /** Where a point falls on the page itself. The frame is drawn letterboxed (object-contain), so the canvas box is
   * not the page: measuring against the box made every click land off target whenever the panel's shape differed. */
  const pagePoint = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const el = event.currentTarget;
    const box = el.getBoundingClientRect();
    const scale = Math.min(box.width / (el.width || 1), box.height / (el.height || 1));
    const w = el.width * scale;
    const h = el.height * scale;
    const x = (event.clientX - box.left - (box.width - w) / 2) / w;
    const y = (event.clientY - box.top - (box.height - h) / 2) / h;
    return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? { x, y } : null;
  };

  const onClick = (event: React.MouseEvent<HTMLCanvasElement>) => {
    if (!control) return;
    event.currentTarget.focus();
    const point = pagePoint(event);
    if (point) send({ type: "click", ...point });
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (!control) return;
    const mod = event.ctrlKey || event.metaKey;
    if (mod && event.key.toLowerCase() === "v") return; // paste arrives as a paste event, with the text
    event.preventDefault();
    if (mod || event.altKey) {
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      send({ type: "key", key: [mod && "Control", event.altKey && "Alt", event.shiftKey && event.key.length > 1 && "Shift", key].filter(Boolean).join("+") });
    } else if (event.key.length === 1) send({ type: "type", text: event.key });
    else send({ type: "key", key: event.key });
  };

  const onPaste = (event: React.ClipboardEvent) => {
    if (!control) return;
    event.preventDefault();
    const text = event.clipboardData.getData("text");
    if (text) send({ type: "type", text });
  };

  const secure = meta.url.startsWith("https://");
  const recent = meta.cursor; // the backend only sends it for a few seconds after the agent acts
  return (
    <div
      className={cn(
        "flex min-h-0 min-w-0 flex-col overflow-hidden motion-control",
        bare ? "border-t" : "rounded-xl border bg-card",
        bare
          ? control ? "shadow-[inset_0_0_0_1px_var(--brand)]" : ""
          : control ? "border-brand shadow-[0_0_0_1px_var(--brand)]" : agentBusy && online && !idle ? "stage-presence border-brand/60" : "",
        className,
      )}
    >
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <form
          className="flex min-w-0 flex-1 items-center gap-2 rounded-full bg-muted px-3 py-1.5"
          onSubmit={(event) => {
            event.preventDefault();
            if (control) send({ type: "goto", url: address });
          }}
        >
          {secure ? <LockIcon className="size-3.5 shrink-0 text-muted-foreground" /> : <GlobeIcon className="size-3.5 shrink-0 text-muted-foreground" />}
          <input
            aria-label="Address"
            className="min-w-0 flex-1 bg-transparent text-sm outline-none disabled:cursor-default"
            disabled={!control || idle}
            onBlur={() => (editing.current = false)}
            onChange={(event) => setAddress(event.target.value)}
            onFocus={() => (editing.current = true)}
            placeholder={idle ? "The browser is off" : "Nothing open yet"}
            value={idle ? "" : address}
          />
        </form>
        <Button disabled={idle} onClick={toggleControl} size="sm" variant={control ? "default" : "outline"}>
          {control ? <MousePointer2Icon /> : <HandIcon />}
          {control ? "Give back" : "Take control"}
        </Button>
        {onExpand && (
          <Button aria-label={expanded ? "Dock browser" : "Expand browser"} onClick={onExpand} size="icon-sm" variant="ghost">
            {expanded ? <Minimize2Icon /> : <Maximize2Icon />}
          </Button>
        )}
        {onClose && (
          <Button aria-label="Hide browser" onClick={onClose} size="icon-sm" variant="ghost">
            <XIcon />
          </Button>
        )}
      </div>

      {!idle && tabs.length > 0 && (
        <div aria-label="Browser tabs" className="flex items-end gap-0.5 overflow-x-auto border-b bg-muted/40 px-2 pt-1.5" role="tablist">
          {tabs.map((tab) => {
            const other = sessionId != null && tab.chat != null && tab.chat !== sessionId;
            return (
              <div className={cn("group relative flex h-8 max-w-[11rem] min-w-[6rem] shrink-0 items-center rounded-t-lg border border-b-0 motion-control", tab.viewing ? "border-border bg-card" : "border-transparent hover:bg-accent", other && "opacity-60")} key={tab.id}>
                <button
                  aria-selected={tab.viewing}
                  className="flex min-w-0 flex-1 items-center gap-1.5 ps-2 pe-1 text-start text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={() => send({ type: "view", tab: tab.id })}
                  role="tab"
                  title={`${tab.title || hostOf(tab.url)}\n${tab.url}${tab.agent ? "\nThe agent is working in this tab" : ""}`}
                  type="button"
                >
                  {tab.loading ? <Loader2Icon className="size-3.5 shrink-0 text-muted-foreground motion-safe:animate-spin" /> : tab.icon ? (
                    // eslint-disable-next-line @next/next/no-img-element -- a favicon from any site the agent visits, not an asset we host
                    <img alt="" className="size-3.5 shrink-0 rounded-sm" onError={(e) => (e.currentTarget.style.display = "none")} src={tab.icon} />
                  ) : <GlobeIcon className="size-3.5 shrink-0 text-muted-foreground" />}
                  <span className="min-w-0 flex-1 truncate">{tab.title || hostOf(tab.url) || "New tab"}</span>
                  {tab.agent && <span aria-label="The agent is working in this tab" className="size-1.5 shrink-0 rounded-full bg-brand" />}
                </button>
                {!tab.agent && (
                  <button aria-label={`Let the agent use ${tab.title || tab.id}`} className="hidden size-5 shrink-0 items-center justify-center rounded text-muted-foreground outline-none hover:bg-accent hover:text-foreground focus-visible:flex focus-visible:ring-2 focus-visible:ring-ring group-hover:flex" onClick={() => send({ type: "agent_tab", tab: tab.id })} title="Let the agent work in this tab" type="button">
                    <MousePointer2Icon className="size-3" />
                  </button>
                )}
                {tabs.length > 1 && (
                  <button aria-label={`Close ${tab.title || tab.id}`} className="me-1 flex size-5 shrink-0 items-center justify-center rounded text-muted-foreground opacity-0 outline-none hover:bg-accent hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100" onClick={() => send({ type: "close_tab", tab: tab.id })} type="button">
                    <XIcon className="size-3" />
                  </button>
                )}
              </div>
            );
          })}
          <button aria-label="New tab" className="mb-0.5 ms-1 flex size-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground outline-none motion-control hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" onClick={() => send({ type: "new_tab", url: "https://www.google.com" })} type="button">
            <PlusIcon className="size-4" />
          </button>
        </div>
      )}

      <div className="relative min-h-0 flex-1 bg-muted/40" ref={frame}>
        <canvas
          aria-label="Browser"
          className={cn("absolute inset-0 h-full w-full object-contain outline-none", control ? "cursor-pointer" : "cursor-default", idle && "invisible")}
          onClick={onClick}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          onWheel={(event) => control && send({ type: "scroll", dy: event.deltaY })}
          ref={canvas}
          tabIndex={0}
        />
        {recent && !control && !idle && (
          <span aria-hidden="true" className="agent-ping pointer-events-none absolute size-8 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-brand" key={recent.t} style={{ left: `${recent.x * 100}%`, top: `${recent.y * 100}%` }} />
        )}
        {!online && !trouble && <p className="absolute inset-0 flex items-center justify-center text-muted-foreground text-sm">Connecting…</p>}
        {!online && trouble && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-6 text-center">
            <p className="max-w-xs text-muted-foreground text-sm">{trouble}</p>
            <Button onClick={() => reconnect.current()} size="sm" variant="outline">
              Try again
            </Button>
          </div>
        )}
        {online && idle && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-6 text-center">
            <span className="flex size-12 items-center justify-center rounded-2xl bg-muted"><GlobeIcon className="size-6 text-muted-foreground" strokeWidth={1.4} /></span>
            <div className="flex max-w-xs flex-col gap-1">
              <p className="font-medium text-sm">The agent browser is off</p>
              <p className="text-muted-foreground text-xs">It starts by itself when an agent needs it, in Docker, never on your desktop. You can also start it now.</p>
            </div>
            <Button disabled={starting} onClick={() => { setStarting(true); send({ type: "start" }); }} size="sm">
              <PlayIcon /> {starting ? "Starting…" : "Start browser"}
            </Button>
          </div>
        )}
        {online && !control && agentBusy && !idle && <span className="absolute start-3 bottom-3 rounded-full bg-foreground px-3 py-1 text-background text-xs">Agent is driving</span>}
      </div>
    </div>
  );
}
