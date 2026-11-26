/**
 * Form-state and payload conversion for the code-project test editor
 * (P15-02). The API stores normalized cases (see
 * backend/apps/projects/case_validation.py); these helpers convert
 * between editor-friendly text fields and the wire payload.
 *
 * Literal fields accept either JSON values or Python literal source
 * (`42`, `"text"`, `[1, 2]`, `(1, 2)`, `None`, `b'x'`). JSON-parseable
 * input is sent as a bare JSON value; anything else is sent as
 * `{"literal": "<source>"}` for server-side `ast.literal_eval`
 * validation. Non-finite JSON numbers (e.g. `1e999` → Infinity) fall
 * back to literal source so the server rejects them rather than
 * silently storing `null`.
 */

import type { CodeProjectTest } from "../api/client";

export type TestKind = CodeProjectTest["kind"];
export type TestVisibility = CodeProjectTest["visibility"];

export interface CliCaseForm {
  shape: "cli";
  name: string;
  /** One argv string per line; blank lines are ignored. */
  argsText: string;
  stdin: string;
  expectedStdout: string;
  expectedStderr: string;
  exitCode: string;
}

export interface FunctionCaseForm {
  shape: "function";
  name: string;
  /** One Python/JSON literal source per argument. */
  args: string[];
  expectedMode: "literal" | "matcher";
  expectedLiteral: string;
  expectedMatcher: string;
  /** Optional exact stream assertions; blank = not asserted. */
  expectedStdout: string;
  expectedStderr: string;
  /** Whether each stream assertion is active (key presence is opt-in
      server-side, so "" only asserts empty output when asserted). */
  assertStdout: boolean;
  assertStderr: boolean;
}

export type CaseForm = CliCaseForm | FunctionCaseForm;

export interface TestFormState {
  name: string;
  kind: TestKind;
  points: string;
  visibility: TestVisibility;
  timeoutSeconds: string;
  source: string;
  targetFunction: string;
  /** Detail fields revealed to students when visibility is "visible". */
  revealedFields: string[];
  cases: CaseForm[];
}

/** Revealable detail fields per test kind (ADR 0046). */
export const REVEALED_FIELD_OPTIONS: Record<
  TestKind,
  { value: string; label: string }[]
> = {
  unit_test: [
    { value: "output", label: "Captured stdout/stderr and exit code" },
    { value: "source", label: "The test source itself" },
  ],
  cli: [
    { value: "arguments", label: "Arguments (argv)" },
    { value: "stdin", label: "stdin" },
    { value: "stdout", label: "Observed stdout" },
    { value: "stderr", label: "Observed stderr" },
    { value: "exit_code", label: "Observed exit code" },
    { value: "expected_stdout", label: "Expected stdout" },
    { value: "expected_stderr", label: "Expected stderr" },
    { value: "expected_exit_code", label: "Expected exit code" },
  ],
  function: [
    { value: "arguments", label: "Supplied arguments" },
    { value: "expected", label: "Expected return value / matcher" },
    { value: "actual", label: "Actual return value" },
    { value: "stdout", label: "Observed stdout" },
    { value: "stderr", label: "Observed stderr" },
    { value: "expected_stdout", label: "Expected stdout" },
    { value: "expected_stderr", label: "Expected stderr" },
  ],
};

export function emptyCaseForm(kind: Exclude<TestKind, "unit_test">): CaseForm {
  if (kind === "cli") {
    return {
      shape: "cli",
      name: "",
      argsText: "",
      stdin: "",
      expectedStdout: "",
      expectedStderr: "",
      exitCode: "0",
    };
  }
  return {
    shape: "function",
    name: "",
    args: [],
    expectedMode: "literal",
    expectedLiteral: "",
    expectedMatcher: "",
    expectedStdout: "",
    expectedStderr: "",
    assertStdout: false,
    assertStderr: false,
  };
}

/** Re-shape a case when the test kind changes; only the label survives. */
export function convertCaseForm(
  caseForm: CaseForm,
  kind: Exclude<TestKind, "unit_test">,
): CaseForm {
  if (caseForm.shape === kind) return caseForm;
  return { ...emptyCaseForm(kind), name: caseForm.name };
}

export function emptyTestForm(kind: TestKind = "unit_test"): TestFormState {
  return {
    name: "",
    kind,
    points: "",
    visibility: "hidden",
    timeoutSeconds: "60",
    source: "",
    targetFunction: "",
    revealedFields: [],
    cases: kind === "unit_test" ? [] : [emptyCaseForm(kind)],
  };
}

/** Convert one literal text field to the API's literal payload. */
export function literalFieldToPayload(text: string): unknown {
  const trimmed = text.trim();
  if (trimmed === "") {
    // An untouched field most likely means the empty string.
    return { literal: '""' };
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed === "number" && !Number.isFinite(parsed)) {
      return { literal: trimmed };
    }
    return parsed;
  } catch {
    return { literal: trimmed };
  }
}

function storedLiteralToText(value: unknown): string {
  if (value !== null && typeof value === "object" && !Array.isArray(value)) {
    const record = value as Record<string, unknown>;
    if (typeof record.literal === "string") return record.literal;
    if (typeof record.matcher === "string") return record.matcher;
  }
  return typeof value === "string" ? value : JSON.stringify(value) ?? "";
}

interface StoredCase {
  name?: string;
  matcher?: unknown;
  args?: unknown;
  stdin?: unknown;
  expected_stdout?: unknown;
  expected_stderr?: unknown;
  expected_exit_code?: unknown;
  arguments?: unknown;
  expected?: unknown;
}

function asCase(value: unknown): StoredCase {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as StoredCase)
    : {};
}

function storedCaseToForm(kind: Exclude<TestKind, "unit_test">, value: unknown): CaseForm {
  const stored = asCase(value);
  const name = typeof stored.name === "string" ? stored.name : "";
  if (kind === "cli") {
    const args = Array.isArray(stored.args) ? stored.args : [];
    return {
      shape: "cli",
      name,
      argsText: args.map((a) => String(a)).join("\n"),
      stdin: typeof stored.stdin === "string" ? stored.stdin : "",
      expectedStdout:
        typeof stored.expected_stdout === "string" ? stored.expected_stdout : "",
      expectedStderr:
        typeof stored.expected_stderr === "string" ? stored.expected_stderr : "",
      exitCode:
        typeof stored.expected_exit_code === "number"
          ? String(stored.expected_exit_code)
          : "0",
    };
  }
  const args = Array.isArray(stored.arguments) ? stored.arguments : [];
  const expected = asCase(stored.expected);
  const matcherText = typeof expected.matcher === "string" ? expected.matcher : null;
  return {
    shape: "function",
    name,
    args: args.map((a) => storedLiteralToText(a)),
    expectedMode: matcherText !== null ? "matcher" : "literal",
    expectedLiteral: matcherText !== null ? "" : storedLiteralToText(stored.expected),
    expectedMatcher: matcherText ?? "",
    expectedStdout:
      typeof stored.expected_stdout === "string" ? stored.expected_stdout : "",
    expectedStderr:
      typeof stored.expected_stderr === "string" ? stored.expected_stderr : "",
    assertStdout: "expected_stdout" in stored,
    assertStderr: "expected_stderr" in stored,
  };
}

export function testToForm(test: CodeProjectTest): TestFormState {
  const storedCases = Array.isArray(test.cases) ? test.cases : [];
  return {
    name: test.name,
    kind: test.kind,
    points: test.points,
    visibility: test.visibility,
    timeoutSeconds: String(test.timeout_seconds),
    source: test.source,
    targetFunction: test.target_function,
    revealedFields: Array.isArray(test.revealed_fields)
      ? test.revealed_fields.filter((f): f is string => typeof f === "string")
      : [],
    cases:
      test.kind === "unit_test"
        ? []
        : storedCases.map((c) =>
            storedCaseToForm(test.kind as Exclude<TestKind, "unit_test">, c),
          ),
  };
}

function caseToPayload(form: CaseForm): Record<string, unknown> {
  if (form.shape === "cli") {
    const payload: Record<string, unknown> = {
      args: form.argsText
        .split("\n")
        .filter((line) => line.length > 0),
      stdin: form.stdin,
      expected_stdout: form.expectedStdout,
      expected_stderr: form.expectedStderr,
      expected_exit_code: form.exitCode.trim() === "" ? 0 : Number(form.exitCode),
    };
    if (form.name.trim().length > 0) payload.name = form.name.trim();
    return payload;
  }
  const payload: Record<string, unknown> = {
    arguments: form.args.map((arg) => literalFieldToPayload(arg)),
    expected:
      form.expectedMode === "matcher"
        ? { matcher: form.expectedMatcher }
        : literalFieldToPayload(form.expectedLiteral),
  };
  // Stream assertions are opt-in: the key is sent only when asserted,
  // so "" asserts empty output rather than skipping the check.
  if (form.assertStdout) payload.expected_stdout = form.expectedStdout;
  if (form.assertStderr) payload.expected_stderr = form.expectedStderr;
  if (form.name.trim().length > 0) payload.name = form.name.trim();
  return payload;
}

export interface TestPayload {
  name: string;
  kind: TestKind;
  points: string;
  visibility: TestVisibility;
  timeout_seconds: number;
  source: string;
  cases: unknown[];
  target_function: string;
  revealed_fields: string[];
  expected_revision?: number;
}

export function formToPayload(form: TestFormState, revision?: number): TestPayload {
  const valid = new Set(
    REVEALED_FIELD_OPTIONS[form.kind].map((o) => o.value),
  );
  return {
    name: form.name.trim(),
    kind: form.kind,
    points: form.points.trim(),
    visibility: form.visibility,
    timeout_seconds: form.timeoutSeconds.trim() === "" ? 60 : Number(form.timeoutSeconds),
    source: form.kind === "unit_test" ? form.source : "",
    cases: form.kind === "unit_test" ? [] : form.cases.map(caseToPayload),
    target_function: form.kind === "function" ? form.targetFunction.trim() : "",
    revealed_fields: form.revealedFields.filter((f) => valid.has(f)),
    expected_revision: revision,
  };
}
