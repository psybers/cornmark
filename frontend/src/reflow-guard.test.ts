import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "index.css"), "utf8");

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
