"use client";

// The Design node's sheet and state (backend/app/features/design). The owner drops, pastes or uploads reference images;
// connecting the node to Claude lets the lead see them (MCP design_refs) and write the design plan, shown here. The
// crew never gets the images: Claude passes them what each ticket needs as words. useDesign is shared by the canvas
// node and this sheet, so a drop on either one lands in the same list.

import { FolderOpenIcon, ImageIcon, NotebookPenIcon, PlugIcon, Trash2Icon, UnplugIcon, UploadIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useDesignChanged } from "@/components/agent-events";
import { StatusBadge } from "@/components/kit";
import { fail, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { connectDesign, deleteDesignImage, type DesignState, designPath, imageFiles, uploadDesignImages } from "@/lib/design";
import { cn } from "@/lib/utils";
import type { DesignNodeData } from "../viewport/design-node";
import { Sheet, type SheetTab } from "./spotlight";

export type DesignApi = {
  state: DesignState | null;
  node: DesignNodeData;
  upload: (files: File[]) => Promise<void>;
  connect: (connected: boolean) => Promise<void>;
  remove: (imageId: string) => Promise<void>;
};

/** The Design node's live state for one mission; null path while the mission has no Design node. */
export function useDesign(missionId: number | null, enabled: boolean): DesignApi {
  const changed = useDesignChanged(missionId);
  const api = useApi<DesignState>(enabled && missionId !== null ? designPath(missionId) : null, { live: changed });
  const [uploading, setUploading] = useState(false);
  const reload = api.reload;
  const state = enabled ? api.data : null;

  const upload = useCallback(
    async (files: File[]) => {
      if (missionId === null || files.length === 0) return;
      setUploading(true);
      try {
        const result = await uploadDesignImages(missionId, files);
        if (result.refused.length > 0) notify(`${result.refused.length} file${result.refused.length === 1 ? "" : "s"} not added`, result.refused.map((r) => `${r.name}: ${r.reason}`).join("\n"));
        await reload();
      } catch (error) {
        fail(error, "Could not add the images");
      } finally {
        setUploading(false);
      }
    },
    [missionId, reload],
  );
  const connect = useCallback(
    async (connected: boolean) => {
      if (missionId === null) return;
      try {
        await connectDesign(missionId, connected);
        await reload();
      } catch (error) {
        fail(error, connected ? "Could not connect the Design node" : "Could not disconnect the Design node");
      }
    },
    [missionId, reload],
  );
  const remove = useCallback(
    async (imageId: string) => {
      if (missionId === null) return;
      try {
        await deleteDesignImage(missionId, imageId);
        await reload();
      } catch (error) {
        fail(error, "Could not remove the image");
      }
    },
    [missionId, reload],
  );

  const images = state?.images ?? [];
  const node: DesignNodeData = {
    images: [...images].reverse().map((image) => image.url),
    count: images.length,
    connected: Boolean(state?.connected),
    unseen: state?.unseen ?? 0,
    uploading,
  };
  return { state, node, upload, connect, remove };
}

/** Images pasted anywhere on the page (outside a text field) go to the Design node while `active`. */
export function useDesignPaste(active: boolean, upload: (files: File[]) => Promise<void>) {
  useEffect(() => {
    if (!active) return;
    const onPaste = (event: ClipboardEvent) => {
      if (event.target instanceof Element && event.target.closest("input, textarea, [contenteditable='true']")) return;
      const files = imageFiles(event.clipboardData);
      if (files.length === 0) return;
      event.preventDefault();
      void upload(files);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [active, upload]);
}

type DesignTab = "images" | "plan";

function formatSize(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function DesignSheet({ design, onClose }: { design: DesignApi; onClose: () => void }) {
  const [tab, setTab] = useState<DesignTab>("images");
  const [dragOver, setDragOver] = useState(false);
  const [zoom, setZoom] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const { state, node, upload, connect, remove } = design;
  const images = state?.images ?? [];
  const zoomed = images.find((image) => image.id === zoom) ?? null;

  const tabs: SheetTab<DesignTab>[] = [
    { id: "images", label: "Images", icon: <ImageIcon className="size-3.5" />, count: images.length || undefined },
    { id: "plan", label: "Claude's plan", icon: <NotebookPenIcon className="size-3.5" /> },
  ];

  return (
    <Sheet
      header={
        <>
          <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-brand-soft text-brand">
            <FolderOpenIcon className="size-4.5" />
          </span>
          <span className="flex min-w-0 flex-col">
            <h2 className="font-heading font-semibold text-base leading-tight">Design</h2>
            <span className="text-[11px] text-muted-foreground">reference images only Claude sees; it turns them into the design plan</span>
          </span>
          <StatusBadge dot label={node.connected ? "connected to Claude" : "not connected"} size="sm" tone={node.connected ? "success" : "neutral"} />
          <Button className="ms-auto" onClick={() => void connect(!node.connected)} size="xs" variant={node.connected ? "outline" : "default"}>
            {node.connected ? <UnplugIcon className="size-3" /> : <PlugIcon className="size-3" />}
            {node.connected ? "Disconnect" : "Connect to Claude"}
          </Button>
        </>
      }
      label="Design spotlight"
      onClose={onClose}
      onTab={setTab}
      tab={tab}
      tabs={tabs}
    >
      {tab === "images" ? (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
          <div
            className={cn(
              "flex flex-col items-center gap-2 rounded-xl border border-dashed px-4 py-6 text-center transition-colors",
              dragOver ? "border-brand bg-brand/5" : "bg-muted/30",
            )}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragOver(false);
            }}
            onDragOver={(event) => {
              if (Array.from(event.dataTransfer.types).includes("Files")) {
                event.preventDefault();
                setDragOver(true);
              }
            }}
            onDrop={(event) => {
              event.preventDefault();
              setDragOver(false);
              void upload(imageFiles(event.dataTransfer));
            }}
          >
            <UploadIcon className="size-5 text-muted-foreground" />
            <p className="text-xs">
              Drop images here, paste with <kbd className="rounded border px-1 font-mono text-[10px]">Ctrl V</kbd>, or
            </p>
            <Button disabled={node.uploading} onClick={() => input.current?.click()} size="sm" variant="outline">
              {node.uploading ? "Uploading…" : "Choose images"}
            </Button>
            <input
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="hidden"
              multiple
              onChange={(event) => {
                void upload(Array.from(event.target.files ?? []));
                event.target.value = "";
              }}
              ref={input}
              type="file"
            />
            <p className="text-[10px] text-muted-foreground">PNG, JPEG, WebP or GIF, up to 20 MB each and 40 in all. They stay on this machine, outside the repo.</p>
          </div>

          {!node.connected && images.length > 0 && (
            <p className="rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-[11px] text-warning-foreground">
              Claude can&apos;t see these yet. Connect the node to Claude (the button above, or drag the folder&apos;s port onto Claude).
            </p>
          )}
          {node.connected && node.unseen > 0 && (
            <p className="text-[11px] text-muted-foreground">
              {node.unseen} image{node.unseen === 1 ? "" : "s"} Claude hasn&apos;t looked at yet. It is told at its next turn.
            </p>
          )}

          {images.length > 0 && (
            <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {images.map((image) => (
                <li className="group relative overflow-hidden rounded-lg border bg-muted/30" key={image.id}>
                  <button className="block aspect-[4/3] w-full outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setZoom(image.id)} title={image.name} type="button">
                    {/* eslint-disable-next-line @next/next/no-img-element -- an owner upload served by the API */}
                    <img alt={image.name} className="size-full object-cover" loading="lazy" src={image.url} />
                  </button>
                  <div className="flex items-center gap-1 px-2 py-1 text-[10px] text-muted-foreground">
                    <span className="min-w-0 flex-1 truncate" title={image.name}>
                      {image.name}
                    </span>
                    <span className="shrink-0 tabular-nums">
                      {image.w}×{image.h} · {formatSize(image.size)}
                    </span>
                  </div>
                  <Button
                    aria-label={`Remove ${image.name}`}
                    className="absolute end-1 top-1 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                    onClick={() => void remove(image.id)}
                    size="icon-xs"
                    variant="secondary"
                  >
                    <Trash2Icon />
                  </Button>
                </li>
              ))}
            </ul>
          )}

          {zoomed && (
            <button
              aria-label="Close the preview"
              className="fixed inset-0 z-50 flex cursor-zoom-out items-center justify-center bg-background/85 p-6 backdrop-blur-sm"
              onClick={() => setZoom(null)}
              type="button"
            >
              {/* eslint-disable-next-line @next/next/no-img-element -- an owner upload served by the API */}
              <img alt={zoomed.name} className="max-h-full max-w-full rounded-lg border shadow-2xl" src={zoomed.url} />
            </button>
          )}
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-4">
          {state?.plan ? (
            <>
              <p className="mb-2 text-[10px] text-muted-foreground">
                Written by Claude{state.plan_at ? ` at ${new Date(state.plan_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : ""}. The crew gets the parts each ticket needs.
              </p>
              <pre className="whitespace-pre-wrap break-words font-sans text-xs leading-relaxed">{state.plan}</pre>
            </>
          ) : (
            <p className="px-2 py-10 text-center text-muted-foreground text-xs">
              {node.connected
                ? "Claude hasn't written the design plan yet. Tell it what to build; it studies the images first."
                : "Connect the node to Claude, then tell it what to build. It writes the design plan from your images."}
            </p>
          )}
        </div>
      )}
    </Sheet>
  );
}
