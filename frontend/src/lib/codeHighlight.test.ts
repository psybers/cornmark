import { describe, expect, it } from "vitest";

import { highlightFile, languageForPath } from "./codeHighlight";

describe("languageForPath", () => {
  it("maps common extensions", () => {
    expect(languageForPath("src/solution.py")).toBe("python");
    expect(languageForPath("main.tsx")).toBe("tsx");
    expect(languageForPath("dir.with.dots/file")).toBeNull();
    expect(languageForPath("Makefile")).toBeNull();
  });
});

describe("highlightFile", () => {
  it("returns null for unsupported extensions", async () => {
    expect(await highlightFile("hello", "notes.txt")).toBeNull();
  });

  it("produces contiguous segments covering the whole file", async () => {
    const text = 'def f(x):\n    return "hi"  # comment\n';
    const segments = await highlightFile(text, "solution.py");
    expect(segments).not.toBeNull();
    expect(segments!.length).toBeGreaterThan(1);
    expect(segments![0].start).toBe(0);
    expect(segments![segments!.length - 1].end).toBe(text.length);
    for (let i = 1; i < segments!.length; i++) {
      expect(segments![i].start).toBe(segments![i - 1].end);
    }
  });

  it("assigns token classes to keywords and strings", async () => {
    const text = 'def f():\n    return "hi"\n';
    const segments = (await highlightFile(text, "a.py"))!;
    const joined = segments.map((s) => `${s.className}:${text.slice(s.start, s.end)}`);
    expect(joined.some((s) => s.includes("token keyword") && s.endsWith(":def"))).toBe(true);
    expect(joined.some((s) => s.includes("token string") && s.includes('"hi"'))).toBe(true);
  });
});
