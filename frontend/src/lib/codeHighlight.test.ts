import { describe, expect, it } from "vitest";

import {
  highlightCode,
  highlightFile,
  languageForPath,
} from "./codeHighlight";

describe("languageForPath", () => {
  it("maps common extensions", () => {
    expect(languageForPath("src/solution.py")).toBe("python");
    expect(languageForPath("src/Calc.hs")).toBe("haskell");
    expect(languageForPath("src/Notes.lhs")).toBe("haskell");
    expect(languageForPath("main.pl")).toBe("prolog");
    expect(languageForPath("tests/calc.plt")).toBe("prolog");
    expect(languageForPath("solver.pro")).toBe("prolog");
    expect(languageForPath("Sources/Calc.swift")).toBe("swift");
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

  it("highlights Prolog sources", async () => {
    const text = "add(X, Y, Z) :- Z is X + Y.\n";
    const segments = await highlightFile(text, "calc.pl");
    expect(segments).not.toBeNull();
    expect(segments!.length).toBeGreaterThan(0);
    expect(segments![0].start).toBe(0);
    expect(segments![segments!.length - 1].end).toBe(text.length);
  });

  it("assigns token classes to keywords and strings", async () => {
    const text = 'def f():\n    return "hi"\n';
    const segments = (await highlightFile(text, "a.py"))!;
    const joined = segments.map((s) => `${s.className}:${text.slice(s.start, s.end)}`);
    expect(joined.some((s) => s.includes("token keyword") && s.endsWith(":def"))).toBe(true);
    expect(joined.some((s) => s.includes("token string") && s.includes('"hi"'))).toBe(true);
  });
});

describe("highlightCode", () => {
  it("resolves fence names and aliases", async () => {
    const text = 'def f():\n    return "hi"\n';
    const segments = await highlightCode(text, "python");
    expect(segments).not.toBeNull();
    const joined = segments!.map(
      (s) => `${s.className}:${text.slice(s.start, s.end)}`,
    );
    expect(joined.some((s) => s.includes("token keyword"))).toBe(true);
  });

  it("handles extension-style and alias names", async () => {
    expect(await highlightCode("x", "js")).not.toBeNull();
    expect(await highlightCode("echo hi", "shell")).not.toBeNull();
    expect(await highlightCode("x = 1", "golang")).not.toBeNull();
    expect(await highlightCode("main = putStrLn \"hi\"", "hs")).not.toBeNull();
  });

  it("returns null for unknown or plain-text languages", async () => {
    expect(await highlightCode("x", "notalanguage")).toBeNull();
    expect(await highlightCode("x", "text")).toBeNull();
    expect(await highlightCode("x", "")).toBeNull();
  });
});
