import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const srcRoot = __dirname;

function productionFiles(dir = srcRoot): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) return productionFiles(path);
    if (!/\.(tsx|ts)$/.test(entry) || entry.includes(".test.")) return [];
    return [relative(srcRoot, path)];
  });
}

function readSource(path: string): string {
  return readFileSync(join(srcRoot, path), "utf8");
}

/**
 * A11Y-15 regression guard: content-bearing document images (template
 * page renders, scan/crop images, identity crops) must not carry generic
 * placeholder alternatives. This source scan is deliberately narrow —
 * it catches generic static alternatives and the exact anti-patterns
 * fixed in the audit. The positive behavior (captions, provenance,
 * page numbers, lightbox description wiring) is covered by rendered
 * component assertions in the affected pages' test suites, not here.
 * See docs/alt-text-audit.md for the per-surface classification.
 */
describe("A11Y-15 alt-text guard", () => {
  it("forbids known-generic static alt strings on content-bearing images", () => {
    // Exact-match blocklist (case-insensitive, trimmed). These strings
    // identify neither the document nor its content. Empty alt is fine —
    // it is the correct treatment for decorative images and for images
    // inside separately labelled controls.
    const blocked = new Set([
      "crop",
      "name crop",
      "id crop",
      "marker crop",
      "question crop",
      "image",
      "screenshot",
      "scan",
      "page",
      "template page",
      "question region on the blank template",
    ]);
    const offenders: string[] = [];
    for (const path of productionFiles()) {
      const src = readSource(path);
      // Static forms: alt="x", alt='x', alt={"x"}, alt={'x'}.
      for (const match of src.matchAll(
        /\balt=(?:"([^"]*)"|'([^']*)'|\{"([^"]*)"\}|\{'([^']*)'\})/g,
      )) {
        const raw = match[1] ?? match[2] ?? match[3] ?? match[4] ?? "";
        const value = raw.trim().toLowerCase();
        if (value !== "" && blocked.has(value)) {
          offenders.push(`${path}: alt="${raw}"`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it("forbids the fixed generic template-literal alternatives", () => {
    // Source-level patterns that produced generic output before the
    // A11Y-15 audit — a bare interpolated kind/page with no further
    // meaning. Regression here means the surface lost its exposed
    // provenance/region information again.
    const patterns: [RegExp, string][] = [
      [/alt=\{`\$\{c\.kind\} crop`\}/, "`${c.kind} crop`"],
      [/alt=\{`Template page \$\{page \+ 1\}`\}/, "`Template page ${page + 1}`"],
    ];
    const offenders: string[] = [];
    for (const path of productionFiles()) {
      const src = readSource(path);
      for (const [pattern, label] of patterns) {
        if (pattern.test(src)) offenders.push(`${path}: ${label}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("keeps the shared template-page alternative helper in use", () => {
    // Both template editors must compose their page-render alternative
    // through the shared helper so the region-summary fallback applies
    // uniformly. The helper's behavior itself is unit-tested; the crop
    // provenance, caption labelling, answer-crop page numbers, lightbox
    // caption/description, and the honest-handwriting statement have
    // rendered assertions in the page/component test suites.
    expect(readSource("pages/ExamTemplatePage.tsx")).toContain(
      "templatePageAlt(",
    );
    expect(readSource("pages/PdfTemplatePage.tsx")).toContain(
      "templatePageAlt(",
    );
  });
});
