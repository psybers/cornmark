import { describe, expect, it } from "vitest";

import { applyMdTool, MD_TOOLS } from "./mdTools";

const bold = MD_TOOLS.find((t) => t.title === "Bold")!;
const bullets = MD_TOOLS.find((t) => t.title === "Bulleted list")!;

describe("applyMdTool", () => {
  it("wraps the selection in markers and selects the inserted content", () => {
    const r = applyMdTool("a plain word", 2, 7, bold);
    expect(r.value).toBe("a **plain** word");
    expect(r.value.slice(r.selStart, r.selEnd)).toBe("plain");
  });

  it("uses the placeholder when the selection is empty", () => {
    const r = applyMdTool("ab", 1, 1, bold);
    expect(r.value).toBe("a**bold**b");
    expect(r.value.slice(r.selStart, r.selEnd)).toBe("bold");
  });

  it("prefixes the cursor line for list tools", () => {
    const r = applyMdTool("one\ntwo\nthree", 5, 5, bullets);
    expect(r.value).toBe("one\n- two\nthree");
    expect(r.selStart).toBe(r.selEnd);
    expect(r.selStart).toBe(7);
  });

  it("prefixes the first line when the cursor is at offset 0", () => {
    const r = applyMdTool("abc", 0, 0, bullets);
    expect(r.value).toBe("- abc");
  });
});
