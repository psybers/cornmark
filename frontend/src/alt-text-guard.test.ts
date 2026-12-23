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
 * placeholder alternatives. When the image itself is the content, the
 * alternative has to convey the meaningful information available — page
 * numbers, region labels, scan provenance — or an honest statement that
 * no text equivalent exists. See docs/alt-text-audit.md for the
 * per-surface classification this guard enforces.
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
      for (const match of src.matchAll(/alt="([^"]*)"/g)) {
        const value = match[1].trim().toLowerCase();
        if (value !== "" && blocked.has(value)) {
          offenders.push(`${path}: alt="${match[1]}"`);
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

  it("keeps the audited document-image treatments in place", () => {
    // Template editors: page render alt summarizes the regions marked on
    // the page; the region list below exposes full numeric details.
    expect(readSource("pages/ExamTemplatePage.tsx")).toContain(
      "templatePageAlt(",
    );
    expect(readSource("pages/PdfTemplatePage.tsx")).toContain(
      "templatePageAlt(",
    );
    // Crop previews: provenance (sample scan page) in alt and caption.
    expect(readSource("pages/ExamTemplatePage.tsx")).toContain(
      "identity crop from sample scan page",
    );
    // Verify-matches crops: kind plus page in the visible caption.
    expect(readSource("pages/VerifyMatchesPage.tsx")).toContain(
      "{c.kind}, page {c.page + 1}",
    );
    // Answer crops: packet page exposed when known; handwriting honest
    // statement near the grouping interface.
    expect(readSource("pages/AnswerGroupsPage.tsx")).toContain(
      "of the submission`",
    );
    expect(readSource("pages/AnswerGroupsPage.tsx")).toContain(
      "no\n              text transcription is available",
    );
    // Enlarged-image dialog: visible caption wired with aria-describedby.
    const lightbox = readSource("components/ScreenshotLightbox.tsx");
    expect(lightbox).toContain("aria-describedby={alt ? captionId : undefined}");
    expect(lightbox).toContain('id={captionId}');
  });
});
