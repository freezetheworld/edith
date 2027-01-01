"use client";

// The whole file in a modal: markdown rendered the way the chat renders it, JSON formatted (with a tree and a raw view), everything
// else as a code block. Copy it, download it, or open the vault for notes.

import { DownloadIcon, ExternalLinkIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { CopyButton } from "@/components/rich/copy-button";
import { CodeBlock } from "@/components/rich/code-block";
import { RichText } from "@/components/rich/rich-text";
import { Button } from "@/components/ui/button";
import { Dialog, DialogHeader, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { bytesLabel, type FileContent, type FileMeta } from "@/lib/files";
import { FileIcon } from "./file-icon";

function download(file: FileContent) {
  const url = URL.createObjectURL(new Blob([file.text], { type: "text/plain;charset=utf-8" }));
  const link = Object.assign(document.createElement("a"), { href: url, download: file.name });
  link.click();
  URL.revokeObjectURL(url);
}

function Body({ file }: { file: FileContent }) {
  if (file.kind === "markdown") return <RichText source={file.text} />;
  if (file.kind === "json") {
    // Pretty-printed, and shown with the same Formatted / Tree / Raw views as JSON in the chat (when it parses).
    let pretty = file.text;
    try {
      pretty = JSON.stringify(JSON.parse(file.text), null, 2);
    } catch {
      return <CodeBlock lang="json" open text={file.text} />;
    }
    return <CodeBlock lang="json" open={false} text={pretty} />;
  }
  return <CodeBlock lang={file.lang} open text={file.text} />;
}

export function FileViewer({ file, onClose }: { file: FileMeta | null; onClose: () => void }) {
  const [state, setState] = useState<{ path: string; content?: FileContent; error?: string } | null>(null);
  useEffect(() => {
    if (!file) return;
    let live = true;
    api<FileContent>(`/files/content?path=${encodeURIComponent(file.path)}`)
      .then((content) => live && setState({ path: file.path, content }))
      .catch((error: Error) => live && setState({ path: file.path, error: error.message }));
    return () => {
      live = false;
    };
  }, [file]);
  const current = file && state?.path === file.path ? state : null;
  return (
    <Dialog onOpenChange={(open) => !open && onClose()} open={file !== null}>
      {file && (
        <DialogPopup className="max-w-3xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 pe-8">
              <FileIcon className="size-5 shrink-0 text-muted-foreground" kind={file.kind} />
              <span className="min-w-0 truncate">{file.title}</span>
            </DialogTitle>
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground text-xs">
              <code className="rounded bg-muted px-1.5 py-0.5">{file.path}</code>
              <span>{file.where === "vault" ? "Vault" : "Workspace"}</span>
              <span>
                {bytesLabel(file.bytes)} · {file.lines} line{file.lines === 1 ? "" : "s"}
              </span>
            </p>
          </DialogHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-2">
            {!current && <Skeleton className="h-48" />}
            {current?.error && <p className="rounded-lg bg-destructive/10 p-3 text-destructive-foreground text-sm">{current.error}</p>}
            {current?.content && <Body file={current.content} />}
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t px-6 py-3">
            {current?.content && (
              <>
                <CopyButton label="Copy" text={current.content.text} />
                <Button onClick={() => download(current.content as FileContent)} size="sm" variant="outline">
                  <DownloadIcon /> Download
                </Button>
              </>
            )}
            {file.where === "vault" && (
              <Button className="ms-auto" render={<Link href="/vault" />} size="sm" variant="ghost">
                <ExternalLinkIcon /> Open the vault
              </Button>
            )}
          </div>
        </DialogPopup>
      )}
    </Dialog>
  );
}
