/**
 * A11Y-07 regression guard: the lighter tokens below fail WCAG 1.4.3
 * for meaningful normal-size text (white-on-sky-600 ≈ 4.06:1;
 * slate-400 ≈ 2.5:1; slate-500 ≈ 4.4:1 on tinted chip/table-header
 * backgrounds). Scan the source tree so they are not reintroduced.
 * The source-viewer cases additionally audit every Prism token color against
 * every background that can appear behind normal-size source text (ADA-04).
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

// Backgrounds underneath normal-size source text in the staff and learner
// viewers. Utility-generated colors are the nearest sRGB hex values of the
// Tailwind v4 palette entries; the selection hex is the exact authored color.
// Selection is opaque so its contrast does not depend on alpha-compositing
// over the base or annotation backgrounds.
const SOURCE_VIEWER_BACKGROUNDS = [
  ["slate-50 base", "#f8fafc"],
  ["amber-200 annotation range", "#fee685"],
  ["violet-100 selected annotation range", "#ede9fe"],
  ["sky-100 draft/native selection", "#e0f2fe"],
] as const;

function relativeLuminance(hex: string): number {
  const channels = [1, 3, 5].map((offset) => parseInt(hex.slice(offset, offset + 2), 16) / 255);
  const linear = channels.map((channel) =>
    channel <= 0.04045 ? channel / 12.92 : Math.pow((channel + 0.055) / 1.055, 2.4),
  );
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrastRatio(foreground: string, background: string): number {
  const first = relativeLuminance(foreground);
  const second = relativeLuminance(background);
  const lighter = Math.max(first, second);
  const darker = Math.min(first, second);
  return (lighter + 0.05) / (darker + 0.05);
}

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

  it("keeps source-viewer syntax tokens at WCAG AA contrast on every viewer background", () => {
    const css = readFileSync(join(__dirname, "index.css"), "utf8");
    const tokenColors = new Map<string, string>();
    for (const match of css.matchAll(
      /((?:\s*\.token\.[a-z-]+\s*,?)+)\s*\{[^}]*?color:\s*(#[0-9a-f]{6})/gi,
    )) {
      for (const token of match[1].matchAll(/\.token\.([a-z-]+)/gi)) {
        tokenColors.set(token[1], match[2].toLowerCase());
      }
    }

    for (const token of [
      "comment",
      "punctuation",
      "property",
      "string",
      "operator",
      "variable",
      "keyword",
      "regex",
    ]) {
      expect(tokenColors.has(token), `missing .token.${token} color rule`).toBe(true);
    }

    // The staff and learner viewers render normal-size (`text-xs`) source.
    // Every syntax token must clear the normal-text threshold not only on the
    // slate-50 viewer background, but also on the annotation/selection ranges
    // that can appear behind the same tokens.
    const failures: string[] = [];
    for (const [token, color] of tokenColors) {
      for (const [backgroundName, background] of SOURCE_VIEWER_BACKGROUNDS) {
        const ratio = contrastRatio(color, background);
        if (ratio < 4.5) {
          failures.push(
            `.token.${token} ${color} on ${backgroundName}: ${ratio.toFixed(2)}:1`,
          );
        }
      }
    }
    expect(failures).toEqual([]);
  });

  it("keeps staff and learner source-review surfaces on the audited viewer styling", () => {
    const viewerPattern = /source-viewer[^"']*bg-slate-50[^"']*text-xs/;
    const annotatedViewer = readFileSync(
      join(__dirname, "components/AnnotatedSourceView.tsx"),
      "utf8",
    );
    const staffAttemptPage = readFileSync(
      join(__dirname, "pages/CodeProjectAttemptPage.tsx"),
      "utf8",
    );
    const learnerReview = readFileSync(
      join(__dirname, "components/LearnerAttemptReview.tsx"),
      "utf8",
    );
    const css = readFileSync(join(__dirname, "index.css"), "utf8");

    expect(annotatedViewer).toMatch(viewerPattern);
    expect(staffAttemptPage).toMatch(viewerPattern);
    for (const source of [annotatedViewer, staffAttemptPage]) {
      expect(source).toContain("bg-amber-200");
      expect(source).toContain("bg-violet-100");
      expect(source).not.toContain("bg-violet-300");
    }
    expect(css).toMatch(
      /\.source-viewer ::selection,\s*\.source-viewer mark\.draft-selection\s*\{\s*background-color:\s*#e0f2fe;/,
    );
    expect(learnerReview).toContain("<AnnotatedSourceView");
  });
});
