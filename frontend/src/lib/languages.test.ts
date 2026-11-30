import { describe, expect, it } from "vitest";

import { getLanguageUi } from "./languages";

describe("getLanguageUi", () => {
  it("returns Racket metadata for racket projects", () => {
    const ui = getLanguageUi("racket");
    expect(ui.name).toBe("racket");
    expect(ui.label).toBe("Racket");
    expect(ui.unitTestRunner).toBe("rackunit");
    expect(ui.supportsDependencies).toBe(true);
  });

  it("falls back to Python for unknown languages", () => {
    expect(getLanguageUi("cobol").name).toBe("python");
    expect(getLanguageUi(null).name).toBe("python");
    expect(getLanguageUi(undefined).name).toBe("python");
  });
});
