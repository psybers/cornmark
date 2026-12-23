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
