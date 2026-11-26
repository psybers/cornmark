import { describe, expect, it } from "vitest";

import {
  emptyTestForm,
  formToPayload,
  literalFieldToPayload,
  testToForm,
  type FunctionCaseForm,
} from "./caseForms";
import type { CodeProjectTest } from "../api/client";

describe("literalFieldToPayload", () => {
  it("passes JSON values through as bare literals", () => {
    expect(literalFieldToPayload("42")).toBe(42);
    expect(literalFieldToPayload('"hi"')).toBe("hi");
    expect(literalFieldToPayload("true")).toBe(true);
    expect(literalFieldToPayload("null")).toBeNull();
    expect(literalFieldToPayload("[1, 2]")).toEqual([1, 2]);
    expect(literalFieldToPayload('{"a": 1}')).toEqual({ a: 1 });
  });

  it("wraps Python-only literal source", () => {
    expect(literalFieldToPayload("(1, 2)")).toEqual({ literal: "(1, 2)" });
    expect(literalFieldToPayload("None")).toEqual({ literal: "None" });
    expect(literalFieldToPayload("b'x'")).toEqual({ literal: "b'x'" });
    expect(literalFieldToPayload("{1, 2}")).toEqual({ literal: "{1, 2}" });
  });

  it("treats blank input as the empty string", () => {
    expect(literalFieldToPayload("   ")).toEqual({ literal: '""' });
  });

  it("routes non-finite JSON numbers to literal source for server rejection", () => {
    expect(literalFieldToPayload("1e999")).toEqual({ literal: "1e999" });
  });
});

describe("formToPayload", () => {
  it("builds a unit_test payload without cases", () => {
    const form = { ...emptyTestForm("unit_test"), name: "u", points: "5.00", source: "x" };
    const payload = formToPayload(form, 3);
    expect(payload).toMatchObject({
      name: "u",
      kind: "unit_test",
      points: "5.00",
      source: "x",
      cases: [],
      target_function: "",
      expected_revision: 3,
    });
  });

  it("builds a CLI case payload", () => {
    const form = emptyTestForm("cli");
    form.name = "cli test";
    form.cases = [
      {
        shape: "cli",
        name: "case one",
        argsText: "--flag\nvalue\n\nskipped-blank",
        stdin: "in",
        expectedStdout: "out",
        expectedStderr: "err",
        exitCode: "2",
      },
    ];
    const payload = formToPayload(form);
    expect(payload.cases).toEqual([
      {
        name: "case one",
        args: ["--flag", "value", "skipped-blank"],
        stdin: "in",
        expected_stdout: "out",
        expected_stderr: "err",
        expected_exit_code: 2,
      },
    ]);
  });

  it("omits blank case names and defaults the exit code", () => {
    const form = emptyTestForm("cli");
    form.cases = [
      {
        shape: "cli",
        name: "  ",
        argsText: "",
        stdin: "",
        expectedStdout: "ok",
        expectedStderr: "",
        exitCode: "0",
      },
    ];
    expect(formToPayload(form).cases).toEqual([
      {
        args: [],
        stdin: "",
        expected_stdout: "ok",
        expected_stderr: "",
        expected_exit_code: 0,
      },
    ]);
  });

  it("builds function literal and matcher expectations", () => {
    const form = emptyTestForm("function");
    form.targetFunction = "add";
    form.revealedFields = ["arguments"];
    const literalCase: FunctionCaseForm = {
      shape: "function",
      name: "",
      args: ["1", "(2, 3)", "None"],
      expectedMode: "literal",
      expectedLiteral: "[1, 2]",
      expectedMatcher: "",
      expectedStdout: "",
      expectedStderr: "",
      assertStdout: false,
      assertStderr: false,
    };
    const matcherCase: FunctionCaseForm = {
      shape: "function",
      name: "regex",
      args: ["'abc'"],
      expectedMode: "matcher",
      expectedLiteral: "",
      expectedMatcher: "re.match(r'[a-z]+', $result)",
      expectedStdout: "",
      expectedStderr: "",
      assertStdout: false,
      assertStderr: false,
    };
    form.cases = [literalCase, matcherCase];
    const payload = formToPayload(form);
    expect(payload.target_function).toBe("add");
    expect(payload.revealed_fields).toEqual(["arguments"]);
    expect(payload.cases).toEqual([
      {
        arguments: [1, { literal: "(2, 3)" }, { literal: "None" }],
        expected: [1, 2],
      },
      {
        name: "regex",
        arguments: [{ literal: "'abc'" }],
        expected: { matcher: "re.match(r'[a-z]+', $result)" },
      },
    ]);
  });
});

describe("testToForm round-trip", () => {
  it("converts a stored function test back to editable form state", () => {
    const stored: CodeProjectTest = {
      id: 7,
      name: "fn",
      kind: "function",
      points: "2.00",
      visibility: "visible",
      timeout_seconds: 30,
      source: "",
      cases: [
        {
          name: "c1",
          arguments: [{ literal: "1" }, { literal: "(1, 2)" }],
          expected: { literal: "'ok'" },
        },
        {
          arguments: [],
          expected: { matcher: "len($result) > 0" },
        },
      ],
      target_function: "add",
      revealed_fields: ["arguments", "actual"],
      position: 0,
    };
    const form = testToForm(stored);
    expect(form.kind).toBe("function");
    expect(form.targetFunction).toBe("add");
    expect(form.revealedFields).toEqual(["arguments", "actual"]);
    expect(form.cases).toHaveLength(2);
    const first = form.cases[0];
    expect(first.shape).toBe("function");
    if (first.shape === "function") {
      expect(first.name).toBe("c1");
      expect(first.args).toEqual(["1", "(1, 2)"]);
      expect(first.expectedMode).toBe("literal");
      expect(first.expectedLiteral).toBe("'ok'");
    }
    const second = form.cases[1];
    if (second.shape === "function") {
      expect(second.expectedMode).toBe("matcher");
      expect(second.expectedMatcher).toBe("len($result) > 0");
    }
    // Round-trip produces an equivalent payload (bare JSON literals are
    // re-canonicalized server-side to the same {"literal": ...} form).
    expect(formToPayload(form).cases).toEqual([
      {
        name: "c1",
        arguments: [1, { literal: "(1, 2)" }],
        expected: { literal: "'ok'" },
      },
      {
        arguments: [],
        expected: { matcher: "len($result) > 0" },
      },
    ]);
  });

  it("converts a stored CLI test back to form state", () => {
    const stored: CodeProjectTest = {
      id: 8,
      name: "cli",
      kind: "cli",
      points: "1.00",
      visibility: "hidden",
      timeout_seconds: 60,
      source: "",
      cases: [
        {
          args: ["a", "b"],
          stdin: "x",
          expected_stdout: "y",
          expected_stderr: "",
          expected_exit_code: 0,
        },
      ],
      target_function: "",
      revealed_fields: [],
      position: 0,
    };
    const form = testToForm(stored);
    const first = form.cases[0];
    expect(first.shape).toBe("cli");
    if (first.shape === "cli") {
      expect(first.argsText).toBe("a\nb");
      expect(first.stdin).toBe("x");
      expect(first.expectedStdout).toBe("y");
    }
    expect(formToPayload(form).cases).toEqual(stored.cases);
  });

  it("round-trips explicit empty stream assertions", () => {
    const stored: CodeProjectTest = {
      id: 9,
      name: "fn",
      kind: "function",
      points: "1.00",
      visibility: "visible",
      timeout_seconds: 60,
      source: "",
      cases: [
        {
          arguments: [],
          expected: { literal: "None" },
          expected_stdout: "",
          expected_stderr: "err\n",
        },
      ],
      target_function: "f",
      revealed_fields: [],
      position: 0,
    };
    const form = testToForm(stored);
    const first = form.cases[0];
    if (first.shape === "function") {
      // Key presence survives the round-trip: "" still asserts empty.
      expect(first.assertStdout).toBe(true);
      expect(first.assertStderr).toBe(true);
      expect(first.expectedStderr).toBe("err\n");
    }
    expect(formToPayload(form).cases).toEqual(stored.cases);
    // Unasserted streams send no keys at all.
    const bare = emptyTestForm("function");
    bare.cases = [
      {
        shape: "function",
        name: "",
        args: [],
        expectedMode: "literal",
        expectedLiteral: "None",
        expectedMatcher: "",
        expectedStdout: "ignored",
        expectedStderr: "",
        assertStdout: false,
        assertStderr: false,
      },
    ];
    expect(formToPayload(bare).cases).toEqual([
      { arguments: [], expected: { literal: "None" } },
    ]);
  });
});
