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
  showArguments: boolean;
  showExpected: boolean;
  showActual: boolean;
  cases: CaseForm[];
}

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
    showArguments: false,
    showExpected: false,
    showActual: false,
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
    showArguments: test.show_arguments,
    showExpected: test.show_expected,
    showActual: test.show_actual,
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
  show_arguments: boolean;
  show_expected: boolean;
  show_actual: boolean;
  expected_revision?: number;
}

export function formToPayload(form: TestFormState, revision?: number): TestPayload {
  const isFunction = form.kind === "function";
  return {
    name: form.name.trim(),
    kind: form.kind,
    points: form.points.trim(),
    visibility: form.visibility,
    timeout_seconds: form.timeoutSeconds.trim() === "" ? 60 : Number(form.timeoutSeconds),
    source: form.kind === "unit_test" ? form.source : "",
    cases: form.kind === "unit_test" ? [] : form.cases.map(caseToPayload),
    target_function: isFunction ? form.targetFunction.trim() : "",
    show_arguments: isFunction && form.showArguments,
    show_expected: isFunction && form.showExpected,
    show_actual: isFunction && form.showActual,
    expected_revision: revision,
  };
}
