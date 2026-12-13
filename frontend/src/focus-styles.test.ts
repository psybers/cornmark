import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "index.css"), "utf8");

describe("systematic focus-visible styling", () => {
  it("defines one base-layer sky focus ring for keyboard-focusable controls", () => {
    expect(css).toContain("@layer base");
    expect(css).toContain("):focus-visible");
    expect(css).toContain("outline: 2px solid var(--color-sky-600)");
    expect(css).toContain("outline-offset: 2px");
  });

  it("covers links, native controls, editable regions, and tabindex widgets", () => {
    for (const selector of [
      "a[href]",
      "button",
      'input:not([type="hidden"])',
      "select",
      "textarea",
      "summary",
      '[contenteditable]:not([contenteditable="false"])',
      '[tabindex]:not([tabindex="-1"])',
    ]) {
      expect(css).toContain(selector);
    }
  });
});
