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

describe("A11Y-28 link/button visual distinction", () => {
  it("does not reintroduce hover-only underline styling in production markup", () => {
    // `hover:underline` was the one-off pattern behind both residual
    // color-alone links and buttons misrepresented as links. Inline links in
    // prose use InlineLink/InlineRouterLink (permanent underline); compact
    // text actions use the shared Button text/textDanger/subtle variants
    // (padding + hover background, no underline); navigation chips and
    // disclosure summaries carry permanent underlines where needed. Anything
    // genuinely justified must be allowlisted here with a documented reason
    // in docs/link-button-distinction-audit.md.
    const allowlist: string[] = [];

    const offenders = productionTsxFiles()
      .filter((path) => !allowlist.includes(path))
      .filter((path) => /hover:underline/.test(readSource(path)))
      .sort();

    expect(offenders).toEqual([]);
  });

  it("keeps the standardized primitives available for the shared treatments", () => {
    const inline = readSource("components/InlineLink.tsx");
    expect(inline).toContain("underline underline-offset-2");
    expect(inline).not.toContain("hover:underline");

    const button = readSource("components/Button.tsx");
    for (const variant of ['text: "text-sky-700 hover:bg-sky-100"', 'textDanger: "text-red-700 hover:bg-red-100"']) {
      expect(button).toContain(variant);
    }
    expect(button).toContain('subtle: "text-slate-700 hover:bg-slate-100"');
  });

  it("keeps grading navigation matrix links permanently underlined", () => {
    for (const path of [
      "pages/GradingMatrixPage.tsx",
      "pages/QuizGradingPage.tsx",
      "pages/CodeProjectGradingPage.tsx",
    ]) {
      const src = readSource(path);
      expect(src).not.toContain("hover:underline");
      expect(src).toContain("underline underline-offset-2");
    }
  });
});
