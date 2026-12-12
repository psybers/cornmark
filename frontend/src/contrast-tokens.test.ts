/**
 * A11Y-07 regression guard: the lighter tokens below fail WCAG 1.4.3
 * for meaningful normal-size text (white-on-sky-600 ≈ 4.06:1;
 * slate-400 ≈ 2.5:1; slate-500 ≈ 4.4:1 on tinted chip/table-header
 * backgrounds). Scan the source tree so they are not reintroduced.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

function* tsxFiles(dir: string): Generator<string> {
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) {
      if (entry !== "node_modules") yield* tsxFiles(path);
    } else if (/\.tsx?$/.test(entry) && !entry.endsWith(".test.tsx") && entry !== "contrast-tokens.test.ts") {
      yield path;
    }
  }
}

const FORBIDDEN = [/\bbg-sky-600\b/, /\btext-slate-400\b/, /\btext-slate-500\b/];

describe("accessible contrast tokens", () => {
  it("no failing tokens remain in component sources", () => {
    const offenders: string[] = [];
    for (const file of tsxFiles(join(__dirname))) {
      const src = readFileSync(file, "utf8");
      for (const pattern of FORBIDDEN) {
        if (pattern.test(src)) offenders.push(`${file}: ${pattern}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});
