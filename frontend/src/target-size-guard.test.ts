import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const srcRoot = __dirname;

function productionTsxFiles(dir = srcRoot): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) return productionTsxFiles(path);
    if (
      !(entry.endsWith(".tsx") || entry.endsWith(".ts")) ||
      entry.endsWith(".test.tsx") ||
      entry.endsWith(".test.ts") ||
      entry.endsWith(".d.ts")
    )
      return [];
    return [relative(srcRoot, path)];
  });
}

function readSource(path: string): string {
  return readFileSync(join(srcRoot, path), "utf8");
}

/**
 * A11Y-17 regression guard (WCAG 2.2 SC 2.5.8 Target Size, Minimum —
 * 24×24 CSS px). The audit normalization shipped three systemic layers:
 *
 *  1. The shared `Button` primitive enforces `min-h-6`/`min-w-6` on every
 *     size with flex centering, fixing the ~250 compact-button usages at
 *     once (previously `xs` rendered ~20px tall and single-glyph labels
 *     narrower than 24px wide).
 *  2. The `.hit-slop` CSS utility expands small visual affordances
 *     (template/option region resize handles, overlay remove buttons) to a
 *     real 24×24 hit area through a centered pseudo-element.
 *  3. One-off compact controls (Markdown toolbar, mode toggle, close
 *     buttons, reorder/drag controls) carry explicit min-size classes.
 *
 * This scan is deliberately static and narrow: it pins the primitives and
 * forbids the exact tiny-target anti-patterns fixed in the audit. Rendered
 * behavior is asserted in the affected components' own test suites, and
 * manual measurement evidence lives in docs/target-size-audit.md.
 */
describe("A11Y-17 target size guard", () => {
  it("keeps the 24px floor in the shared Button size tokens", () => {
    const button = readSource("components/Button.tsx");
    for (const size of ["xs", "sm", "md", "lg"]) {
      expect(button).toContain(`${size}: "min-h-6 min-w-6`);
    }
    // Flex centering keeps short labels centered when the minimum grows
    // the box beyond its content size.
    expect(button).toContain("inline-flex items-center justify-center");
  });

  it("keeps the hit-slop utility definition in the global stylesheet", () => {
    const css = readSource("index.css");
    expect(css).toContain(".hit-slop::after");
    // The 24px floor is the default of the per-axis custom properties;
    // only the region editors' adaptive resize handles may set them
    // (small-region exception documented in docs/target-size-audit.md).
    expect(css).toContain("min-width: var(--hit-slop-min-x, 24px)");
    expect(css).toContain("min-height: var(--hit-slop-min-y, 24px)");
  });

  it("keeps the adaptive region-handle logic shared by both region editors", () => {
    // The small-region adaptation (drop crowding midpoint handles, shrink
    // glyphs, fit hit-slop) lives in one shared module so the two editors
    // cannot drift apart.
    const lib = readSource("lib/regionHandles.ts");
    expect(lib).toContain("planRegionHandles");
    expect(lib).toContain("MIDPOINT_MIN_EDGE");
    for (const path of [
      "components/templateRegionEditor.tsx",
      "components/OptionRegionsEditor.tsx",
    ]) {
      const src = readSource(path);
      expect(src).toContain("planRegionHandles");
      expect(src).toContain("useRenderedSize");
    }
    // Nothing outside the region editors may shrink the hit-slop floor.
    for (const path of productionTsxFiles()) {
      if (
        path.includes("templateRegionEditor") ||
        path.includes("OptionRegionsEditor") ||
        path.includes("regionHandles")
      ) {
        continue;
      }
      expect(readSource(path)).not.toContain("--hit-slop-min-x");
      expect(readSource(path)).not.toContain("--hit-slop-min-y");
    }
  });

  it("keeps hit-slop on the compact overlay/precision affordances from the audit", () => {
    const optionRegions = readSource("components/OptionRegionsEditor.tsx");
    // 16px overlay remove button (inside the region's own top-left
    // corner, so its hit area can never leave the region box and collide
    // with neighbors/chrome) and 12px resize handle.
    expect(optionRegions).toContain(
      "hit-slop absolute left-0.5 top-0.5 flex h-4 w-4",
    );
    expect(optionRegions).toContain(
      "hit-slop absolute -bottom-1 -right-1 h-3 w-3",
    );
    const templateRegions = readSource("components/templateRegionEditor.tsx");
    expect(templateRegions).toContain(
      "hit-slop pointer-events-auto absolute h-3 w-3",
    );
  });

  it("forbids new tiny fixed-size interactive targets without hit-slop", () => {
    // `<button>` elements whose class carries a fixed size below 24px
    // (h-2/w-2, h-3/w-3, h-4/w-4 fixed pairs) must not reappear unless the
    // element also carries hit-slop — the one sanctioned pattern for
    // keeping a small visual glyph with a compliant hit area. SVG icons
    // inside buttons are unaffected: they are not the interactive element.
    const offenders: string[] = [];
    const buttonTag = /<button\b.{0,800}?>/gs;
    for (const path of productionTsxFiles()) {
      const src = readSource(path);
      for (const match of src.matchAll(buttonTag)) {
        const tag = match[0];
        const tinyFixed = /\bh-2\b|\bw-2\b|\bh-3\b(?!\.5)|\bw-3\b(?!\.5)|\bh-4 w-4\b|\bp-0\.5\b/.test(
          tag,
        );
        if (tinyFixed && !tag.includes("hit-slop") && !tag.includes("min-h-6")) {
          const line = src.slice(0, match.index).split("\n").length;
          offenders.push(`${path}:${line}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it("requires hit-slop elements to establish their own positioning context", () => {
    // .hit-slop::after is absolutely positioned: without `absolute` or
    // `relative` on the element itself the slop would resolve against an
    // ancestor and enlarge the wrong area (or nothing useful) — the one
    // dangerous misuse of the utility.
    const offenders: string[] = [];
    const classAttr = /className="([^"]*hit-slop[^"]*)"/g;
    for (const path of productionTsxFiles()) {
      const src = readSource(path);
      for (const match of src.matchAll(classAttr)) {
        const cls = match[1];
        if (!/\b(absolute|relative)\b/.test(cls)) {
          const line = src.slice(0, match.index).split("\n").length;
          offenders.push(`${path}:${line}: ${cls}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it("keeps disclosure summaries padded to the 24px row target", () => {
    // Nit-3 normalization: summaries are full-width but were only 13–20px
    // tall. Padding (not display:flex) preserves the native disclosure
    // triangle while reaching the target floor.
    for (const path of [
      "components/InlineDisclosure.tsx",
      "components/PageTextTranscript.tsx",
    ]) {
      const src = readSource(path);
      const summary = src.match(/<summary className="([^"]*)"/);
      expect(summary).not.toBeNull();
      expect(summary![1]).toMatch(/\bpy-/);
    }
  });

  it("keeps the Markdown toolbar and mode-toggle minimum sizing", () => {
    for (const path of ["components/MarkdownEditor.tsx", "components/MarkdownField.tsx"]) {
      const src = readSource(path);
      expect(src).toContain("min-h-6 min-w-6");
    }
    expect(readSource("components/MarkdownModeToggle.tsx")).toContain("min-h-6");
  });

  it("keeps destructive inline-confirm rows at the widened 8px separation", () => {
    // A11Y-17 item 4: destructive Confirm actions sit 8px (gap-2) from
    // their cancel/keep counterparts rather than the dense 4px default.
    for (const path of [
      "components/QuizQuestionEditor.tsx",
      "components/RubricPanel.tsx",
      "pages/OutlinePage.tsx",
    ]) {
      const src = readSource(path);
      expect(src).not.toContain("gap-1 rounded border border-red-200 bg-red-50");
      expect(src).toContain("gap-2 rounded border border-red-200 bg-red-50");
    }
  });
});
