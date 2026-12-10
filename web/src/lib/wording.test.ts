import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";

const SRC = join(import.meta.dirname, "..");
const BANNED = /\b(demo|synthetic)\b/i;

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.endsWith(".test.ts") ? [path] : [];
  });
}

function withoutComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split("\n")
    .map((line) => (line.trim().startsWith("//") ? "" : line))
    .join("\n");
}

describe("the interface never calls itself a demo", () => {
  test("no user-visible text says demo or synthetic", () => {
    const hits = sources(SRC).flatMap((path) =>
      withoutComments(readFileSync(path, "utf8"))
        .split("\n")
        .filter((line) => BANNED.test(line))
        .map((line) => `${path.slice(SRC.length + 1)}: ${line.trim()}`),
    );
    assert.deepEqual(hits, []);
  });
});
