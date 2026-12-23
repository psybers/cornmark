import { describe, expect, it } from "vitest";

import { templatePageAlt } from "./imageAlt";

describe("templatePageAlt", () => {
  it("names the page within the document and lists marked regions", () => {
    expect(
      templatePageAlt(0, 3, [
        { kind: "name", page: 0 },
        { kind: "id", page: 0 },
        { kind: "question", page: 0, label: "Q1" },
        { kind: "question", page: 1, label: "Q2" },
      ]),
    ).toBe("Template page 1 of 3 — regions: name, id, question Q1");
  });

  it("says honestly when no regions are marked on the page", () => {
    expect(templatePageAlt(1, 2, [])).toBe("Template page 2 of 2 — no regions marked");
  });
});

describe("templatePageAlt enumeration cap", () => {
  it("falls back to a count summary when titles make the name too long", () => {
    const longTitle = "Essay: ".repeat(20);
    const alt = templatePageAlt(0, 2, [
      { kind: "question", page: 0, label: longTitle },
      { kind: "question", page: 0, label: longTitle },
    ]);
    expect(alt).toBe(
      "Template page 1 of 2 — 2 regions marked; details follow in the region list",
    );
  });

  it("keeps the enumeration when it stays concise", () => {
    expect(templatePageAlt(0, 1, [{ kind: "name", page: 0 }])).toBe(
      "Template page 1 of 1 — regions: name",
    );
  });
});
