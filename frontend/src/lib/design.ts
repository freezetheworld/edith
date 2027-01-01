// The Design node's API (backend/app/features/design): the owner's reference images for a mission, whether the node is
// connected to Claude, and the design plan Claude wrote from them. Only the lead sees the images (MCP design_refs).

import { api, ApiRequestError } from "./api";

export type DesignImage = { id: string; name: string; mime: string; size: number; w: number; h: number; at: string; url: string };

export type DesignState = {
  connected: boolean;
  images: DesignImage[];
  /** Images Claude has not looked at yet. */
  unseen: number;
  plan: string;
  plan_at: string | null;
};

export type UploadResult = { added: DesignImage[]; refused: { name: string; reason: string }[] };

export const designPath = (missionId: number) => `/design/missions/${missionId}`;

/** Upload images (multipart; api() only speaks JSON). Non-images are left out before they are sent. */
export async function uploadDesignImages(missionId: number, files: readonly File[]): Promise<UploadResult> {
  const form = new FormData();
  for (const file of files) if (file.type.startsWith("image/")) form.append("files", file, file.name || "pasted.png");
  if (!form.has("files")) return { added: [], refused: files.map((file) => ({ name: file.name, reason: "not an image" })) };
  let response: Response;
  try {
    response = await fetch(`/api/v1${designPath(missionId)}/images`, { method: "POST", body: form, credentials: "same-origin" });
  } catch {
    throw new ApiRequestError(0, "network_error", "Can't reach the server. Check your connection and try again.");
  }
  const json = await response.json().catch(() => null);
  if (!response.ok) throw new ApiRequestError(response.status, json?.error?.code ?? "http_error", json?.error?.message ?? `Upload failed (${response.status}).`);
  return json.data as UploadResult;
}

export const deleteDesignImage = (missionId: number, imageId: string) => api(`${designPath(missionId)}/images/${imageId}`, { method: "DELETE" });

export const connectDesign = (missionId: number, connected: boolean) => api<DesignState>(designPath(missionId), { method: "PUT", body: { connected } });

/** Image files from a drop or a paste (clipboard screenshots arrive as items, not files, in some browsers). */
export function imageFiles(data: DataTransfer | null): File[] {
  if (!data) return [];
  const files = Array.from(data.files ?? []).filter((file) => file.type.startsWith("image/"));
  if (files.length > 0) return files;
  return Array.from(data.items ?? [])
    .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
    .map((item) => item.getAsFile())
    .filter((file): file is File => file !== null);
}
