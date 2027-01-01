import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

// The page must only ever talk to its own origin; the Next proxy carries everything to the backend. A browser refuses to connect to
// some ports outright (6666 is one: net::ERR_UNSAFE_PORT), which once left the live browser view stuck on "Connecting..." while the
// agent worked unseen. These checks keep every socket on the page's origin, whatever port the backend runs on.

const SRC = new URL("../src", import.meta.url).pathname;

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

const sources = files(SRC).map((path) => ({ path: path.slice(SRC.length + 1), lines: readFileSync(path, "utf8").split("\n") }));
const code = (line: string) => line.trim() && !line.trim().startsWith("//") && !line.trim().startsWith("*") && !line.trim().startsWith("/*");

test("every WebSocket is opened on the page's own origin", () => {
  const bad: string[] = [];
  for (const { path, lines } of sources) {
    lines.forEach((line, i) => {
      if (code(line) && line.includes("new WebSocket(") && !/new WebSocket\((sameOriginWs\(|wsUrl\))/.test(line)) bad.push(`${path}:${i + 1}: ${line.trim()}`);
    });
  }
  assert.deepEqual(bad, [], "open sockets with sameOriginWs(path) (or a wsUrl built from window.location.host), never with a backend address");
});

test("an EventSource is a relative, same-origin path", () => {
  const bad: string[] = [];
  for (const { path, lines } of sources) {
    lines.forEach((line, i) => {
      if (code(line) && line.includes("new EventSource(") && !/new EventSource\("\//.test(line)) bad.push(`${path}:${i + 1}: ${line.trim()}`);
    });
  }
  assert.deepEqual(bad, []);
});

test("no component knows the backend's address or port", () => {
  const bad: string[] = [];
  for (const { path, lines } of sources) {
    lines.forEach((line, i) => {
      if (!code(line) || line.includes("base_url")) return; // (a model provider's own address, such as local Ollama, is not the backend's)
      if (/NEXT_PUBLIC_SANCTUARY(?!_(BUILD|COMMIT|DEPLOYED_AT))|apiOrigin|wsOrigin|127\.0\.0\.1:\d|localhost:\d|:6666|:8100/.test(line)) bad.push(`${path}:${i + 1}: ${line.trim()}`);
    });
  }
  assert.deepEqual(bad, [], "talk to /api/v1/... on the page's own origin; the proxy in next.config.ts reaches the backend");
});
