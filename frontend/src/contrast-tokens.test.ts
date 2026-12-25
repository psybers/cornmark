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
    } else if (
      /\.tsx?$/.test(entry) &&
      !entry.endsWith(".test.tsx") &&
      entry !== "contrast-tokens.test.ts"
    ) {
      yield path;
    }
  }
}

const FORBIDDEN = [/\bbg-sky-600\b/, /\btext-slate-400\b/, /\btext-slate-500\b/];

// Utility-generated backgrounds are represented by the nearest sRGB hex
// conversion of their Tailwind v4 OKLCH palette entries. Authored colors
// (selection and state edges) are their exact hex values rather than Tailwind
// names. The source viewers deliberately use opaque backgrounds; Safari may
// still composite native selection over the underlying range, so both that
// authored selection endpoint and every unselected endpoint are audited.
const SOURCE_VIEWER_BACKGROUNDS = [
  ["slate-50 base", "#f8fafc"],
  ["amber-200 annotation range", "#fee685"],
  ["violet-300 selected annotation range", "#c4b4ff"],
  ["authored selection blue", "#74d4ff"],
] as const;

const SELECTED_ANNOTATION_UNDERLINE = "#6d28d9";
const DRAFT_SELECTION_UNDERLINE = "#075985";

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** True only when `token` is a complete whitespace-delimited class token;
 * alpha forms such as bg-amber-200/40, responsive/state variants, and longer
 * lookalikes do not count. */
function hasExactClassToken(source: string, token: string): boolean {
  return new RegExp(
    `(^|[^A-Za-z0-9_:-])${escapeRegExp(token)}(?![A-Za-z0-9_:/-])`,
  ).test(source);
}

function opaqueHexColor(value: string): string | null {
  const normalized = value.trim().toLowerCase();
  return /^#[0-9a-f]{6}$/.test(normalized) ? normalized : null;
}

function relativeLuminance(hex: string): number {
  const channels = [1, 3, 5].map(
    (offset) => parseInt(hex.slice(offset, offset + 2), 16) / 255,
  );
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

function sourceViewerClassTokens(source: string, fileName: string): Set<string> {
  const match = source.match(/className="([^"]*\bsource-viewer\b[^"]*)"/);
  expect(
    match,
    `${fileName} must keep the source viewer as one static className string for this audit`,
  ).not.toBeNull();
  return new Set(match![1].trim().split(/\s+/));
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

  it("uses exact class-token matching for audited utilities", () => {
    expect(hasExactClassToken('"bg-amber-200"', "bg-amber-200")).toBe(true);
    expect(hasExactClassToken('"bg-amber-200/40"', "bg-amber-200")).toBe(false);
    expect(hasExactClassToken('"bg-amber-2000"', "bg-amber-200")).toBe(false);
    expect(hasExactClassToken('"xbg-amber-200"', "bg-amber-200")).toBe(false);
    expect(hasExactClassToken('"sm:bg-amber-200"', "bg-amber-200")).toBe(false);
    expect(hasExactClassToken('"hover:bg-amber-200"', "bg-amber-200")).toBe(false);
    expect(opaqueHexColor("#aabbcc")).toBe("#aabbcc");
    expect(opaqueHexColor("#aabbccdd")).toBeNull();
    expect(opaqueHexColor("rgb(14 165 233 / 0.4)")).toBeNull();
  });

  it("keeps source-viewer syntax tokens at WCAG AA contrast on every viewer background", () => {
    const css = readFileSync(join(__dirname, "index.css"), "utf8");
    const tokenColors = new Map<string, string>();
    const formatErrors: string[] = [];

    // Deliberate authored-format constraint, not a general CSS cascade
    // parser: token rules are flat comma-separated selector lists, each token
    // appears once, and every rule has exactly one opaque six-digit hex
    // `color` declaration ending in a semicolon. Alpha hex/RGB custom syntax
    // is a format error rather than being silently treated as opaque.
    for (const match of css.matchAll(
      /((?:\s*\.token\.[a-z-]+\s*,?)+)\s*\{([^}]*)\}/gi,
    )) {
      const declarations = [...match[2].matchAll(/\bcolor\s*:\s*([^;]+);/gi)];
      if (declarations.length !== 1) {
        formatErrors.push(`${match[1].trim()}: expected exactly one color declaration`);
        continue;
      }
      const rawColor = declarations[0][1];
      const color = opaqueHexColor(rawColor);
      if (color === null) {
        formatErrors.push(
          `${match[1].trim()}: color ${rawColor.trim()} is not an opaque six-digit hex value`,
        );
        continue;
      }
      for (const token of match[1].matchAll(/\.token\.([a-z-]+)/gi)) {
        if (tokenColors.has(token[1])) {
          formatErrors.push(`.token.${token[1]}: duplicate color rule`);
        } else {
          tokenColors.set(token[1], color);
        }
      }
    }
    expect(formatErrors).toEqual([]);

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
    // that can appear behind the same tokens. Auditing both the authored
    // selection color and the unselected endpoints bounds browser-specific
    // selection compositing between those colors.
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

  it("keeps source-range state underlines at non-text contrast on adjacent backgrounds", () => {
    // Fill colors alone remain intentionally light enough for dark syntax
    // text, so they cannot provide a 3:1 boundary against every adjacent
    // fill. The underline is the visual-state cue required for WCAG
    // 1.4.11-style non-text distinction; hue is supplementary, not the
    // sole state indicator. Native text selection remains a transient
    // direct-manipulation browser state, while application-controlled draft
    // and selected-annotation marks receive explicit underlines.
    const failures: string[] = [];
    const cases = [
      ["selected annotation underline", SELECTED_ANNOTATION_UNDERLINE],
      ["draft selection underline", DRAFT_SELECTION_UNDERLINE],
    ] as const;
    for (const [name, underline] of cases) {
      for (const [backgroundName, background] of SOURCE_VIEWER_BACKGROUNDS) {
        const ratio = contrastRatio(underline, background);
        if (ratio < 3) {
          failures.push(`${name} on ${backgroundName}: ${ratio.toFixed(2)}:1`);
        }
      }
    }
    expect(failures).toEqual([]);
  });

  it("keeps staff and learner source-review surfaces on the audited viewer styling", () => {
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

    for (const [source, fileName] of [
      [annotatedViewer, "AnnotatedSourceView.tsx"],
      [staffAttemptPage, "CodeProjectAttemptPage.tsx"],
    ] as const) {
      const viewerClasses = sourceViewerClassTokens(source, fileName);
      expect(viewerClasses.has("bg-slate-50")).toBe(true);
      expect(viewerClasses.has("text-xs")).toBe(true);
      expect(
        [...viewerClasses].filter((token) => token.startsWith("bg-slate-50/")),
      ).toEqual([]);

      expect(hasExactClassToken(source, "bg-amber-200")).toBe(true);
      expect(hasExactClassToken(source, "bg-violet-300")).toBe(true);
      expect(hasExactClassToken(source, "selected-annotation")).toBe(true);
      expect(source).not.toMatch(/\bbg-(?:slate-50|amber-200|violet-300)\//);
    }
    expect(css).toMatch(
      /\.source-viewer ::selection,\s*\.source-viewer mark\.draft-selection\s*\{[^}]*?background-color:\s*#74d4ff;/,
    );
    const selectedUnderline = css.match(
      /(?:^|\n)\.source-viewer mark\.selected-annotation\s*\{\s*text-decoration-color:\s*#6d28d9;/,
    );
    const draftUnderline = css.match(
      /(?:^|\n)\.source-viewer mark\.draft-selection\s*\{\s*text-decoration-color:\s*#075985;/,
    );
    const sharedUnderline = css.match(
      /(?:^|\n)\.source-viewer mark\.draft-selection,\s*\.source-viewer mark\.selected-annotation\s*\{([^}]*)\}/,
    );
    expect(sharedUnderline?.[1]).toContain("text-decoration-line: underline;");
    expect(sharedUnderline?.[1]).toContain("text-decoration-thickness: 2px;");
    expect(selectedUnderline).not.toBeNull();
    expect(draftUnderline).not.toBeNull();
    expect(css).toMatch(
      /\.source-viewer mark\.draft-selection\s*\{[^}]*?text-decoration-style:\s*dashed;/,
    );
    expect(css).toMatch(
      /\.source-viewer mark\.selected-annotation\s*\{[^}]*?text-decoration-style:\s*solid;/,
    );
    expect(learnerReview).toContain("<AnnotatedSourceView");
  });
});
