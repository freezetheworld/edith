import { BracesIcon, FileCodeIcon, FileTextIcon, NotebookTextIcon } from "lucide-react";
import type { FileKind } from "@/lib/files";

/** The icon for what a file is: notes, data, code, plain text. */
export function FileIcon({ kind, className }: { kind: FileKind; className?: string }) {
  const Icon = kind === "markdown" ? NotebookTextIcon : kind === "json" ? BracesIcon : kind === "code" ? FileCodeIcon : FileTextIcon;
  return <Icon aria-hidden="true" className={className} />;
}
