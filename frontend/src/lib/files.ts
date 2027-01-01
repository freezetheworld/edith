/** Files the agent mentions or writes: a card in the chat shows each one, and the viewer opens the whole file. */

export type FileKind = "markdown" | "text" | "json" | "code";

export type FileMeta = {
  path: string;
  where: "vault" | "workspace";
  kind: FileKind;
  lang: string;
  name: string;
  title: string;
  preview: string;
  bytes: number;
  lines: number;
  modified: string;
};

export type FileContent = FileMeta & { text: string };

const EXT = "md|markdown|txt|json|csv|log|ya?ml|toml|py|mjs|js|tsx?|jsx|css|html|sh|sql";
// A path-looking word that ends in a file type we can show: notes/people/x.md, ~/a/b.json, /home/me/c.py, README.md
const PATH = new RegExp(`(?:~\\/|\\/|\\.{1,2}\\/)?(?:[\\w.@+-]+\\/)*[\\w.@+-]+\\.(?:${EXT})(?![\\w/])`, "gi");

/** Paths named in a piece of text, in order, once each. Links are skipped. Not every match is a real file: the server checks. */
export function findFilePaths(text: string, max = 12): string[] {
  const seen = new Set<string>();
  for (const m of text.replace(/\bhttps?:\/\/\S+/gi, " ").matchAll(PATH)) {
    const path = m[0].replace(/^\.\//, "");
    if (path.length > 3 && !path.startsWith("//") && !seen.has(path)) seen.add(path);
    if (seen.size >= max) break;
  }
  return [...seen];
}

export const bytesLabel = (n: number) => (n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);
