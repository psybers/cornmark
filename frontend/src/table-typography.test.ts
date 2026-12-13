/**
 * Cross-cutting table typography/semantics regression guard. Data tables use
 * one compact density, inherit tabular numeric figures from the table, expose
 * row/column header scope, and keep column headers visually distinct.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

function* tsxFiles(dir: string): Generator<string> {
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) {
      if (entry !== "node_modules") yield* tsxFiles(path);
    } else if (/\.tsx$/.test(entry) && !entry.endsWith(".test.tsx")) {
      yield path;
    }
  }
}

function openingTags(src: string, tag: "table" | "thead" | "th" | "td") {
  return [...src.matchAll(new RegExp(`<${tag}(?:\\s[^>]*)?>`, "g"))].map((m) => m[0]);
}

function classTokens(tag: string): string[] {
  return tag.match(/className="([^"]*)"/)?.[1].split(/\s+/).filter(Boolean) ?? [];
}

describe("standard table typography and semantics", () => {
  it("uses the shared compact table density and tabular numeric figures", () => {
    const offenders: string[] = [];
    for (const file of tsxFiles(join(__dirname))) {
      const src = readFileSync(file, "utf8");
      for (const tag of openingTags(src, "table")) {
        const tokens = classTokens(tag);
        for (const required of ["text-left", "text-sm", "tabular-nums"]) {
          if (!tokens.includes(required)) offenders.push(`${file}: table missing ${required}`);
        }
      }
      for (const tag of [...openingTags(src, "th"), ...openingTags(src, "td")]) {
        const tokens = classTokens(tag);
        if (!tokens.includes("px-3") || !tokens.includes("py-2")) {
          offenders.push(`${file}: nonstandard cell density: ${tag}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it("requires header scope and visually distinct column headers", () => {
    const offenders: string[] = [];
    for (const file of tsxFiles(join(__dirname))) {
      const src = readFileSync(file, "utf8");
      for (const tag of openingTags(src, "th")) {
        const tokens = classTokens(tag);
        if (!/scope="(col|row)"/.test(tag)) offenders.push(`${file}: th missing scope: ${tag}`);
        if (tag.includes('scope="col"') && !tokens.includes("font-semibold")) {
          offenders.push(`${file}: column header missing font-semibold: ${tag}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });
});
