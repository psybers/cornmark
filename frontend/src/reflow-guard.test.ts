import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "index.css"), "utf8");
const gradingPage = readFileSync(join(__dirname, "pages/GradingPage.tsx"), "utf8");

/**
 * A11Y-18: content-sized form controls must never pin the document wider
 * than a narrow viewport (WCAG 1.4.10 reflow, 1.4.12 text spacing). The
 * base-layer cap is what lets long option text wrap inside a 320 CSS px
 * layout instead of forcing page-level horizontal scrolling; the fieldset
 * reset is required because fieldsets otherwise carry a UA-default
 * min-width of min-content and defeat the cap.
 */
describe("reflow guard for content-sized form controls", () => {
  it("caps native form controls at their containing block width", () => {
    expect(css).toMatch(/select,\s*\n?\s*input:not\(\[type="hidden"\]\),\s*\n?\s*textarea\s*\{\s*max-width: 100%/);
  });

  it("drops the UA min-content floor on fieldsets", () => {
    expect(css).toMatch(/fieldset\s*\{\s*min-width: 0/);
  });
});

/**
 * A11Y-18 regression pin: the grading workspace shell must not pin its
 * height to the viewport at narrow widths. A fixed `h-[calc(100vh-*)]`
 * without a responsive prefix makes wrapped toolbars overflow the shell,
 * so later content paints over the overflowed controls and they become
 * unclickable — a loss of functionality under 400%-equivalent zoom. The
 * wide-screen app-shell height is fine because `lg:flex-row` keeps the
 * panes side by side there.
 */
describe("reflow guard for the grading workspace shell", () => {
  it("gates the fixed viewport height behind the wide-screen breakpoint", () => {
    expect(gradingPage).not.toMatch(/[\s"]h-\[calc\(100vh/);
    expect(gradingPage).toContain("lg:h-[calc(100vh-4rem)]");
  });
});
