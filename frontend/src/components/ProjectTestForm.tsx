import { useState, type FormEvent } from "react";

import type { CodeProjectTest } from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  type FieldErrorMap,
  type FieldErrorTargets,
} from "./formErrors";
import { getLanguageUi, type LanguageUi } from "../lib/languages";
import {
  convertCaseForm,
  emptyCaseForm,
  emptyTestForm,
  formToPayload,
  REVEALED_FIELD_OPTIONS,
  testToForm,
  type CaseForm,
  type CliCaseForm,
  type FunctionCaseForm,
  type TestFormState,
  type TestKind,
} from "../lib/caseForms";

const inputClass =
  "mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm";
const labelClass = "block text-sm font-medium";

export interface ProjectTestFormProps {
  /** Existing test to edit, or null/undefined for a new test. */
  test?: CodeProjectTest | null;
  defaultKind?: TestKind;
  /** Project language; selects language-specific field hints. */
  language?: string | null;
  revision?: number;
  submitting: boolean;
  fieldErrors: FieldErrorMap;
  formError: string | null;
  fieldTargets: FieldErrorTargets;
  onSubmit: (payload: ReturnType<typeof formToPayload>) => void;
  onCancel: () => void;
}

/**
 * Draft test editor: kind selector, points/visibility/timeout, unit-test
 * source, and the structured CLI/function case builder. All state is
 * local so server errors never discard typed input.
 */
export function ProjectTestForm({
  test,
  defaultKind = "unit_test",
  language,
  revision,
  submitting,
  fieldErrors,
  formError,
  fieldTargets,
  onSubmit,
  onCancel,
}: ProjectTestFormProps) {
  const [form, setForm] = useState<TestFormState>(() =>
    test ? testToForm(test) : emptyTestForm(defaultKind),
  );
  const lang = getLanguageUi(language);

  function patch(p: Partial<TestFormState>) {
    setForm((f) => ({ ...f, ...p }));
  }

  function patchCase(index: number, next: CaseForm) {
    setForm((f) => ({
      ...f,
      cases: f.cases.map((c, i) => (i === index ? next : c)),
    }));
  }

  function changeKind(kind: TestKind) {
    setForm((f) => ({
      ...f,
      kind,
      source: kind === "unit_test" ? f.source : "",
      cases:
        kind === "unit_test"
          ? []
          : f.cases.length > 0
            ? f.cases.map((c) => convertCaseForm(c, kind as Exclude<TestKind, "unit_test">))
            : [emptyCaseForm(kind as Exclude<TestKind, "unit_test">)],
      targetFunction: kind === "function" ? f.targetFunction : "",
      revealedFields: f.revealedFields.filter((field) =>
        REVEALED_FIELD_OPTIONS[kind].some((o) => o.value === field),
      ),
    }));
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    onSubmit(formToPayload(form, revision));
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4"
      aria-label={test ? `Edit test ${test.name}` : "New test"}
    >
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-sm text-red-700" />
      <div className="grid gap-4 sm:grid-cols-3">
        <div className="sm:col-span-1">
          <label htmlFor="pt-name" className={labelClass}>
            Name
          </label>
          <input
            id="pt-name"
            required
            value={form.name}
            onChange={(e) => patch({ name: e.target.value })}
            {...fieldErrorProps("pt-name", fieldErrors.name)}
            className={inputClass}
          />
          <FieldErrors id="pt-name" messages={fieldErrors.name} />
        </div>
        <div>
          <label htmlFor="pt-kind" className={labelClass}>
            Kind
          </label>
          <select
            id="pt-kind"
            value={form.kind}
            onChange={(e) => changeKind(e.target.value as TestKind)}
            {...fieldErrorProps("pt-kind", fieldErrors.kind)}
            className={inputClass}
          >
            <option value="unit_test">Unit test ({lang.unitTestRunner} source)</option>
            <option value="cli">CLI (argv/stdin → stdout/exit)</option>
            <option value="function">Function (typed args → result)</option>
          </select>
          <FieldErrors id="pt-kind" messages={fieldErrors.kind} />
        </div>
        <div>
          <label htmlFor="pt-points" className={labelClass}>
            Points
          </label>
          <input
            id="pt-points"
            required
            inputMode="decimal"
            value={form.points}
            onChange={(e) => patch({ points: e.target.value })}
            {...fieldErrorProps("pt-points", fieldErrors.points)}
            placeholder="0.00"
            className={inputClass}
          />
          <FieldErrors id="pt-points" messages={fieldErrors.points} />
        </div>
        <div>
          <label htmlFor="pt-visibility" className={labelClass}>
            Visibility to students
          </label>
          <select
            id="pt-visibility"
            value={form.visibility}
            onChange={(e) =>
              patch({ visibility: e.target.value as TestFormState["visibility"] })
            }
            {...fieldErrorProps("pt-visibility", fieldErrors.visibility)}
            className={inputClass}
          >
            <option value="visible">
              Visible — name shown; choose revealed details below
            </option>
            <option value="hidden">
              Hidden — shown as "Hidden N" with points + pass/fail only
            </option>
          </select>
          <FieldErrors id="pt-visibility" messages={fieldErrors.visibility} />
          <p className="mt-1 text-xs text-slate-500">
            Applies while students are still working (before results release) and
            persists after release.
          </p>
        </div>
        <div>
          <label htmlFor="pt-timeout" className={labelClass}>
            Timeout (seconds)
          </label>
          <input
            id="pt-timeout"
            required
            type="number"
            min={1}
            value={form.timeoutSeconds}
            onChange={(e) => patch({ timeoutSeconds: e.target.value })}
            {...fieldErrorProps("pt-timeout", fieldErrors.timeout_seconds)}
            className={inputClass}
          />
          <FieldErrors id="pt-timeout" messages={fieldErrors.timeout_seconds} />
          <p className="mt-1 text-xs text-slate-500">Default 60; operator caps apply.</p>
        </div>
      </div>

      {form.kind === "unit_test" ? (
        <div>
          <label htmlFor="pt-source" className={labelClass}>
            Unit-test source ({lang.unitTestRunner} module)
          </label>
          <textarea
            id="pt-source"
            required
            value={form.source}
            onChange={(e) => patch({ source: e.target.value })}
            {...fieldErrorProps("pt-source", fieldErrors.source)}
            rows={8}
            spellCheck={false}
            className={`${inputClass} font-mono`}
            placeholder={lang.unitTestSourcePlaceholder}
          />
          <FieldErrors id="pt-source" messages={fieldErrors.source} />
          <p className="mt-1 text-xs text-slate-500">{lang.unitTestSourceHint}</p>
        </div>
      ) : null}

      {form.visibility === "visible" ? (
        <fieldset>
          <legend className="text-sm font-medium">
            Details revealed to students (before release and after)
          </legend>
          <div className="mt-1 flex flex-wrap gap-4 text-sm">
            {REVEALED_FIELD_OPTIONS[form.kind].map((option) => (
              <label key={option.value} className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={form.revealedFields.includes(option.value)}
                  onChange={(e) =>
                    patch({
                      revealedFields: e.target.checked
                        ? [...form.revealedFields, option.value]
                        : form.revealedFields.filter((f) => f !== option.value),
                    })
                  }
                />
                {option.label}
              </label>
            ))}
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Hidden tests never reveal any detail fields — students see only the
            "Hidden N" label, points, and pass/fail.
          </p>
        </fieldset>
      ) : null}

      {form.kind === "function" ? (
        <div className="space-y-2 rounded border border-slate-200 p-3">
          <div>
            <label htmlFor="pt-target" className={labelClass}>
              Target function
            </label>
            <input
              id="pt-target"
              required
              value={form.targetFunction}
              onChange={(e) => patch({ targetFunction: e.target.value })}
              {...fieldErrorProps("pt-target", fieldErrors.target_function)}
              placeholder={lang.targetFunctionPlaceholder ?? "e.g. add"}
              className={inputClass}
            />
            <FieldErrors id="pt-target" messages={fieldErrors.target_function} />
            <p className="mt-1 text-xs text-slate-500">
              Discovered across submitted {lang.label} files at run time: exactly one matching
              file is used
              {lang.entrypointGuard ? (
                <>
                  ; ties resolve to the file with an <code>{lang.entrypointGuard}</code> guard
                </>
              ) : (
                "."
              )}
            </p>
          </div>
        </div>
      ) : null}

      {form.kind !== "unit_test" ? (
        <fieldset className="space-y-3">
          <legend className="text-sm font-medium">
            {form.kind === "cli" ? "CLI cases" : "Function cases"}
          </legend>
          <FieldErrors id="case-0-name" messages={fieldErrors.cases} />
          {form.cases.map((caseForm, index) => (
            <CaseEditor
              key={index}
              index={index}
              kind={form.kind as Exclude<TestKind, "unit_test">}
              caseForm={caseForm}
              lang={lang}
              onChange={(next) => patchCase(index, next)}
              onRemove={() =>
                patch({ cases: form.cases.filter((_, i) => i !== index) })
              }
              canRemove={form.cases.length > 1}
            />
          ))}
          <button
            type="button"
            onClick={() =>
              patch({
                cases: [
                  ...form.cases,
                  emptyCaseForm(form.kind as Exclude<TestKind, "unit_test">),
                ],
              })
            }
            className="rounded border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
          >
            Add case
          </button>
        </fieldset>
      ) : null}

      <div className="flex gap-2">
        <button
          type="submit"
          disabled={submitting}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Saving…" : test ? "Save test" : "Add test"}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}

interface CaseEditorProps {
  index: number;
  kind: Exclude<TestKind, "unit_test">;
  caseForm: CaseForm;
  lang: LanguageUi;
  onChange: (next: CaseForm) => void;
  onRemove: () => void;
  canRemove: boolean;
}

function CaseEditor({ index, kind, caseForm, lang, onChange, onRemove, canRemove }: CaseEditorProps) {
  const title = `Case ${index + 1}`;
  return (
    <div className="space-y-3 rounded border border-slate-200 bg-slate-50 p-3">
      <div className="flex items-center justify-between">
        <h4 className="text-sm font-semibold">{title}</h4>
        {canRemove ? (
          <button
            type="button"
            onClick={onRemove}
            className="text-sm text-red-700 hover:underline"
          >
            Remove case
          </button>
        ) : null}
      </div>
      <div>
        <label htmlFor={`case-${index}-name`} className="block text-xs font-medium">
          Label (optional)
        </label>
        <input
          id={`case-${index}-name`}
          value={caseForm.name}
          onChange={(e) => onChange({ ...caseForm, name: e.target.value })}
          className={`${inputClass} mt-0.5`}
          placeholder="e.g. empty input"
        />
      </div>
      {kind === "cli" && caseForm.shape === "cli" ? (
        <CliCaseFields index={index} form={caseForm} onChange={onChange} />
      ) : null}
      {kind === "function" && caseForm.shape === "function" ? (
        <FunctionCaseFields index={index} form={caseForm} lang={lang} onChange={onChange} />
      ) : null}
    </div>
  );
}

function CliCaseFields({
  index,
  form,
  onChange,
}: {
  index: number;
  form: CliCaseForm;
  onChange: (next: CaseForm) => void;
}) {
  const patch = (p: Partial<CliCaseForm>) => onChange({ ...form, ...p });
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="sm:col-span-2">
        <label htmlFor={`case-${index}-args`} className="block text-xs font-medium">
          Arguments (argv, one per line)
        </label>
        <textarea
          id={`case-${index}-args`}
          value={form.argsText}
          onChange={(e) => patch({ argsText: e.target.value })}
          rows={2}
          className={`${inputClass} mt-0.5 font-mono`}
          placeholder={"--input\nfile.txt"}
        />
      </div>
      <div>
        <label htmlFor={`case-${index}-stdin`} className="block text-xs font-medium">
          stdin
        </label>
        <textarea
          id={`case-${index}-stdin`}
          value={form.stdin}
          onChange={(e) => patch({ stdin: e.target.value })}
          rows={2}
          className={`${inputClass} mt-0.5 font-mono`}
        />
      </div>
      <div>
        <label htmlFor={`case-${index}-exit`} className="block text-xs font-medium">
          Expected exit code
        </label>
        <input
          id={`case-${index}-exit`}
          type="number"
          value={form.exitCode}
          onChange={(e) => patch({ exitCode: e.target.value })}
          className={`${inputClass} mt-0.5`}
        />
      </div>
      <div className="sm:col-span-2">
        <label htmlFor={`case-${index}-stdout`} className="block text-xs font-medium">
          Expected stdout
        </label>
        <textarea
          id={`case-${index}-stdout`}
          required
          value={form.expectedStdout}
          onChange={(e) => patch({ expectedStdout: e.target.value })}
          rows={2}
          className={`${inputClass} mt-0.5 font-mono`}
        />
      </div>
      <div className="sm:col-span-2">
        <label htmlFor={`case-${index}-stderr`} className="block text-xs font-medium">
          Expected stderr (optional)
        </label>
        <textarea
          id={`case-${index}-stderr`}
          value={form.expectedStderr}
          onChange={(e) => patch({ expectedStderr: e.target.value })}
          rows={2}
          className={`${inputClass} mt-0.5 font-mono`}
        />
      </div>
    </div>
  );
}

function FunctionCaseFields({
  index,
  form,
  lang,
  onChange,
}: {
  index: number;
  form: FunctionCaseForm;
  lang: LanguageUi;
  onChange: (next: CaseForm) => void;
}) {
  const patch = (p: Partial<FunctionCaseForm>) => onChange({ ...form, ...p });
  return (
    <div className="space-y-3">
      <fieldset>
        <legend className="text-xs font-medium">Arguments</legend>
        {form.args.map((arg, argIndex) => (
          <div key={argIndex} className="mt-1 flex items-center gap-2">
            <label htmlFor={`case-${index}-arg-${argIndex}`} className="sr-only">
              Argument {argIndex + 1}
            </label>
            <input
              id={`case-${index}-arg-${argIndex}`}
              value={arg}
              onChange={(e) =>
                patch({
                  args: form.args.map((a, i) => (i === argIndex ? e.target.value : a)),
                })
              }
              placeholder={'e.g. 42, "text", [1, 2], (1, 2), None'}
              className={`${inputClass} mt-0 flex-1 font-mono`}
            />
            <button
              type="button"
              onClick={() => patch({ args: form.args.filter((_, i) => i !== argIndex) })}
              className="text-sm text-red-700 hover:underline"
              aria-label={`Remove argument ${argIndex + 1}`}
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() => patch({ args: [...form.args, ""] })}
          className="mt-2 rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-white"
        >
          Add argument
        </button>
        <p className="mt-1 text-xs text-slate-500">
          {lang.argumentHint}
        </p>
      </fieldset>
      <fieldset>
        <legend className="text-xs font-medium">Expected result</legend>
        <div className="mt-1 flex gap-4 text-sm">
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={`case-${index}-expected-mode`}
              checked={form.expectedMode === "literal"}
              onChange={() => patch({ expectedMode: "literal" })}
            />
            Literal result
          </label>
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={`case-${index}-expected-mode`}
              checked={form.expectedMode === "matcher"}
              onChange={() => patch({ expectedMode: "matcher" })}
            />
            Matcher expression
          </label>
        </div>
        {form.expectedMode === "literal" ? (
          <div className="mt-2">
            <label htmlFor={`case-${index}-expected`} className="sr-only">
              Expected literal result
            </label>
            <input
              id={`case-${index}-expected`}
              required
              value={form.expectedLiteral}
              onChange={(e) => patch({ expectedLiteral: e.target.value })}
              placeholder={'e.g. 42, "done", [1, 2]'}
              className={`${inputClass} mt-0 font-mono`}
            />
          </div>
        ) : (
          <div className="mt-2">
            <label htmlFor={`case-${index}-matcher`} className="sr-only">
              Matcher expression
            </label>
            <input
              id={`case-${index}-matcher`}
              required
              value={form.expectedMatcher}
              onChange={(e) => patch({ expectedMatcher: e.target.value })}
              placeholder={"e.g. re.match(r'[0-9]+', $result)"}
              className={`${inputClass} mt-0 font-mono`}
            />
            <p className="mt-1 text-xs text-slate-500">{lang.matcherHint}</p>
          </div>
        )}
      </fieldset>
      <fieldset>
        <legend className="text-xs font-medium">Stream assertions (optional)</legend>
        <div className="mt-1 grid gap-3 sm:grid-cols-2">
          <div>
            <label className="flex items-center gap-1.5 text-xs">
              <input
                type="checkbox"
                checked={form.assertStdout}
                onChange={(e) => patch({ assertStdout: e.target.checked })}
              />
              Assert exact stdout
            </label>
            {form.assertStdout ? (
              <>
                <label htmlFor={`case-${index}-exp-stdout`} className="sr-only">
                  Expected stdout
                </label>
                <textarea
                  id={`case-${index}-exp-stdout`}
                  value={form.expectedStdout}
                  onChange={(e) => patch({ expectedStdout: e.target.value })}
                  rows={2}
                  className={`${inputClass} mt-0.5 font-mono`}
                  placeholder="(empty = expect no stdout)"
                />
              </>
            ) : null}
          </div>
          <div>
            <label className="flex items-center gap-1.5 text-xs">
              <input
                type="checkbox"
                checked={form.assertStderr}
                onChange={(e) => patch({ assertStderr: e.target.checked })}
              />
              Assert exact stderr
            </label>
            {form.assertStderr ? (
              <>
                <label htmlFor={`case-${index}-exp-stderr`} className="sr-only">
                  Expected stderr
                </label>
                <textarea
                  id={`case-${index}-exp-stderr`}
                  value={form.expectedStderr}
                  onChange={(e) => patch({ expectedStderr: e.target.value })}
                  rows={2}
                  className={`${inputClass} mt-0.5 font-mono`}
                  placeholder="(empty = expect no stderr)"
                />
              </>
            ) : null}
          </div>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          Compared exactly against the captured streams (result-marker lines
          excluded). Leave a stream unchecked to skip that assertion.
        </p>
      </fieldset>
    </div>
  );
}
