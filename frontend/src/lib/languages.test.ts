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

  it("returns Go metadata for go projects", () => {
    const ui = getLanguageUi("go");
    expect(ui.name).toBe("go");
    expect(ui.label).toBe("Go");
    expect(ui.unitTestRunner).toBe("go test");
    expect(ui.supportsDependencies).toBe(true);
  });

  it("returns Swift metadata for swift projects", () => {
    const ui = getLanguageUi("swift");
    expect(ui.name).toBe("swift");
    expect(ui.label).toBe("Swift");
    expect(ui.unitTestRunner).toBe("XCTest");
    expect(ui.supportsDependencies).toBe(false);
  });

  it("falls back to Python for unknown languages", () => {
    expect(getLanguageUi("cobol").name).toBe("python");
    expect(getLanguageUi(null).name).toBe("python");
    expect(getLanguageUi(undefined).name).toBe("python");
  });
});
