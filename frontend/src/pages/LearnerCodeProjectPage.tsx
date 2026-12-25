import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  addLearnerGroupMember,
  createLearnerAttemptRegradeRequest,
  getAppConfig,
  getLearnerAttemptResults,
  getLearnerProjectGroup,
  listLearnerAttemptAnnotations,
  listLearnerAttempts,
  listLearnerProjects,
  removeLearnerGroupMember,
  submitLearnerAttempt,
  type LearnerAttempt,
  type AppConfig,
  type LearnerGroupDocument,
  type LearnerProject,
  type StudentRegradeRequestSummary,
  type StudentAnnotation,
  type StudentAttemptResults,
} from "../api/client";
import {
  RegradeDisputeForm,
  RegradeRequestStatus,
  hasRegradeRequestContent,
  useRegradeDisputeFocus,
} from "../components/RegradeRequestStatus";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { LearnerAttemptReview } from "../components/LearnerAttemptReview";
import { FilePicker } from "../components/FilePicker";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { HelpLink } from "../components/HelpLink";
import { learnerCourseworkPath } from "../lib/coursePaths";
import { getLanguageUi } from "../lib/languages";
import { AttemptStateBadge } from "../components/StatusBadge";
import { StatusText } from "../components/StatusText";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { InstructorComment } from "../components/feedback";
import {
  buildSubmissionArchive,
  submissionArchiveEntries,
} from "../lib/submissionArchive";
import { projectSubmissionAvailability } from "../lib/submissionAvailability";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatAttempts, formatPoints, formatScoreOutOf } from "../lib/points";
import { useObserverContext } from "../lib/observer";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}


const ATTEMPT_STATE_LABEL: Record<string, string> = {
  pending: "Pending",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

const FAILURE_COPY: Record<string, string> = {
  invalid_source: "The submitted archive could not be read as source code.",
  dependency_resolution:
    "Dependencies for this submission could not be resolved; this attempt did not count against your limit — you can submit again.",
  compile_error:
    "Your code could not be compiled; this attempt did not count against your limit — you can submit again.",
  student_runtime: "Your code raised an error while the tests ran.",
  infrastructure:
    "Grading infrastructure failed; this attempt did not count against your limit — you can submit again.",
};

const FIELD_LABELS: Record<string, string> = {
  arguments: "Arguments",
  stdin: "stdin",
  stdout: "stdout",
  stderr: "stderr",
  exit_code: "Exit code",
  expected_exit_code: "Expected exit code",
  expected: "Expected",
  expected_stdout: "Expected stdout",
  expected_stderr: "Expected stderr",
  actual: "Actual result",
  output: "Output",
  source: "Test source",
};

/** Keys that are case metadata, not instructor-revealed detail fields. */
const CASE_META_KEYS = new Set(["index", "name", "status", "error_code"]);

function formatBytes(value: number): string {
  if (value >= 1024 * 1024) {
    const mib = value / (1024 * 1024);
    return `${Number(mib.toFixed(1))} MiB`;
  }
  if (value >= 1024) {
    const kib = value / 1024;
    return `${Number(kib.toFixed(1))} KiB`;
  }
  return `${value} bytes`;
}

/** Suite-level execution/detail keys. Only unit tests produce these at
 * test level; cli/function execution details belong to individual cases. */
const TEST_LEVEL_DETAIL_KEYS = new Set([
  "exit_code",
  "stdout",
  "stderr",
  "truncated",
  "source",
]);

function hasTestLevelDetail(value: unknown): boolean {
  return value !== null && value !== undefined && value !== "" && value !== false;
}

function renderValue(value: unknown): string {
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2) ?? String(value);
}

function serializedCaseText(value: unknown, key: "literal" | "matcher"): string | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record);
  const text = record[key];
  return keys.length === 1 && keys[0] === key && typeof text === "string"
    ? text
    : null;
}

function renderInlineValue(value: unknown): string {
  const literal = serializedCaseText(value, "literal");
  if (literal !== null) return literal;
  if (typeof value === "string") return value;
  return JSON.stringify(value) ?? String(value);
}

function displayTargetFunction(target: string, language: string): string {
  if (language === "prolog") {
    const match = /^(.*)\/\d+$/.exec(target);
    if (match?.[1]) return match[1];
  }
  return target;
}

function renderCliArgument(value: unknown): string {
  const text = typeof value === "string" ? value : renderInlineValue(value);
  if (text === "") return "''";
  if (/^[A-Za-z0-9_@%+=:,./-]+$/.test(text)) return text;
  return `'${text.replaceAll("'", "'\\''")}'`;
}

function formatCliArguments(value: unknown): unknown {
  if (!Array.isArray(value)) return value;
  if (value.length === 0) return "(no arguments)";
  return value.map((arg) => renderCliArgument(arg)).join(" ");
}

function formatCaseDetailValue(
  key: string,
  value: unknown,
  kind: unknown,
  targetFunction: unknown,
  language: string,
): unknown {
  if (kind === "cli" && key === "arguments") {
    return formatCliArguments(value);
  }
  if (kind !== "function") return value;
  if (key === "expected") {
    const literal = serializedCaseText(value, "literal");
    if (literal !== null) return literal;
    const matcher = serializedCaseText(value, "matcher");
    if (matcher !== null) return `Matcher: ${matcher}`;
    return value;
  }
  if (key === "arguments" && Array.isArray(value)) {
    const args = value.map((arg) => renderInlineValue(arg)).join(", ");
    return typeof targetFunction === "string" && targetFunction
      ? `${displayTargetFunction(targetFunction, language)}(${args})`
      : args;
  }
  return value;
}

function FieldBlock({ label, value }: { label: string; value: unknown }) {
  return (
    <div>
      <p className="font-semibold text-slate-600">{FIELD_LABELS[label] ?? label}</p>
      <pre
        tabIndex={0}
        role="group"
        aria-label={FIELD_LABELS[label] ?? label}
        className="mt-1 max-h-48 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap"
      >
        {renderValue(value)}
      </pre>
    </div>
  );
}

function ExpansionChevron({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`h-4 w-4 shrink-0 text-slate-600 transition-transform ${
        open ? "rotate-90" : ""
      }`}
    >
      <path d="M9 6l6 6-6 6" />
    </svg>
  );
}

function AttemptHeaderTotals({ attempt }: { attempt: LearnerAttempt }) {
  const totals: Array<[string, string | null]> = [
    ["Automated", attempt.automated_total],
    ["Manual", attempt.manual_total],
    ["Combined", attempt.combined_total],
  ];
  const visibleTotals = totals.filter(
    (entry): entry is [string, string] => entry[1] !== null,
  );
  if (visibleTotals.length === 0) return null;
  return (
    <span className="ml-2 inline-flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs font-normal text-slate-600">
      {visibleTotals.map(([label, value]) => (
        <span key={label} className="whitespace-nowrap">
          {label}: <span className="font-medium text-slate-900">{formatPoints(value)}</span>
        </span>
      ))}
    </span>
  );
}

/** Compact attempt identity repeated inside the disclosure panel. It sticks
 * only while that panel is scrolled, so long test output does not separate
 * learners from the attempt number, state, and totals they are inspecting. */
function AttemptPanelContext({ attempt }: { attempt: LearnerAttempt }) {
  return (
    <div className="sticky top-0 z-10 -mx-4 -mt-4 mb-3 border-b border-slate-200 bg-white px-4 py-2 shadow-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="text-sm font-semibold text-slate-900">
          Attempt {attempt.attempt_number} results
        </h3>
        <AttemptStateBadge state={attempt.state}>
          {ATTEMPT_STATE_LABEL[attempt.state] ?? attempt.state}
        </AttemptStateBadge>
        <AttemptHeaderTotals attempt={attempt} />
      </div>
    </div>
  );
}

function AttemptResults({
  results,
  courseId,
  projectId,
  attemptId,
  attemptNumber,
  language,
  isGroupAttempt,
  onRequestFiled,
}: {
  results: StudentAttemptResults;
  courseId: string;
  projectId: number;
  language: string;
  attemptId: number;
  attemptNumber: number;
  isGroupAttempt: boolean;
  onRequestFiled: (
    attemptId: number,
    kind: "test" | "criterion",
    ref: string,
    summary: StudentRegradeRequestSummary,
  ) => void;
}) {
  const observer = useObserverContext();
  const [openRun, setOpenRun] = useState<number | null>(null);
  const testTriggerRefs = useRef(new Map<number, HTMLButtonElement>());
  const failingTests = results.tests
    .map((test, index) => ({ test, index }))
    .filter(({ test }) => !test.passed);
  // One dispute form open at a time, keyed "test:<ref>" / "criterion:<key>".
  const [disputing, setDisputing] = useState<string | null>(null);
  const [disputeBusy, setDisputeBusy] = useState(false);
  const [disputeError, setDisputeError] = useState<unknown>(null);

  // Focus restoration for the trigger ↔ dispute-form swap (WCAG 2.4.3).
  // Several items can offer the dispute action at once, so the shared
  // refs pair is passed only to the item whose trigger opened the form
  // (tracked in state — refs may not be read during render). When the
  // form closes, focus returns to that item's trigger, or its
  // request-history region when a fresh pending request suppresses the
  // trigger.
  const { refs: disputeFocusRefs, onClosed: disputeClosed } =
    useRegradeDisputeFocus(disputing !== null);
  const [disputeFocusKey, setDisputeFocusKey] = useState<string | null>(null);

  // Filing requires the course-wide results release and an open request
  // window (same gates as the endpoint); any resolved request may be
  // re-disputed while the window remains open.
  const canDispute = () => !observer && results.released && results.regrade_requests_enabled;

  async function submitDispute(
    kind: "test" | "criterion",
    ref: string,
    reason: string,
  ) {
    setDisputeBusy(true);
    setDisputeError(null);
    try {
      const created = await createLearnerAttemptRegradeRequest(
        courseId,
        projectId,
        attemptId,
        { target_kind: kind, target_ref: ref, reason },
      );
      disputeClosed();
      onRequestFiled(attemptId, kind, ref, {
        ...created,
        // A freshly filed request is pending — no resolution scores yet.
        score_before: null,
        score_after: null,
      });
      setDisputing(null);
    } catch (e) {
      setDisputeError(e);
    } finally {
      setDisputeBusy(false);
    }
  }

  function jumpToTest(index: number) {
    setOpenRun(index);
    // Let the disclosure render before moving focus. Neither focus step uses
    // preventScroll: keyboard users must see the focus move to the test row.
    // Centering keeps the destination clear of the panel's sticky context
    // header at narrow widths and high zoom.
    window.requestAnimationFrame(() => {
      const target = testTriggerRefs.current.get(index);
      if (!target) return;
      target.focus();
      target.scrollIntoView?.({ block: "center" });
    });
  }

  function disputeControls(
    kind: "test" | "criterion",
    ref: string,
    label: string,
    summaries: StudentRegradeRequestSummary[],
    currentScore?: string | null,
  ) {
    const key = `${kind}:${ref}`;
    if (disputing === key) {
      return (
        <div className="mt-2">
          {isGroupAttempt ? (
            <p className="mb-1 text-xs text-slate-600">
              This is a shared group attempt — your request applies to the
              whole group's grade for this item.
            </p>
          ) : null}
          <RegradeDisputeForm
            itemLabel={label}
            busy={disputeBusy}
            error={disputeError}
            onSubmit={(reason) => void submitDispute(kind, ref, reason)}
            onCancel={() => {
              disputeClosed();
              setDisputing(null);
              setDisputeError(null);
            }}
          />
        </div>
      );
    }
    return (
      <RegradeRequestStatus
        summaries={summaries}
        canDispute={canDispute()}
        timeZone={results.time_zone}
        onDispute={() => {
          setDisputeError(null);
          setDisputeFocusKey(key);
          setDisputing(key);
        }}
        focusRefs={key === disputeFocusKey ? disputeFocusRefs : undefined}
        currentScore={currentScore}
      />
    );
  }

  return (
    <div className="space-y-4">
      {!results.released ||
      (results.late_penalty != null && Number(results.late_penalty) > 0) ||
      !results.complete ||
      (results.selected_attempt_id !== results.attempt_id &&
        results.selected_attempt_id !== null) ? (
        <div className="flex flex-wrap gap-4 rounded border border-slate-200 bg-slate-50 px-4 py-3 text-sm">
          {!results.released ? (
            <span className="text-slate-600">
              Final scores and instructor feedback are released after grading.
            </span>
          ) : null}
          {results.released &&
          results.late_penalty != null &&
          Number(results.late_penalty) > 0 ? (
            <span className="text-amber-700">
              Late penalty −{formatPoints(results.late_penalty!)}
              {results.adjusted_total != null
                ? ` · adjusted ${formatPoints(results.adjusted_total)}`
                : ""}
            </span>
          ) : null}
          {results.released && !results.complete ? (
            <span className="text-amber-700">
              Some criteria are still ungraded.
            </span>
          ) : null}
          {results.released &&
          results.selected_attempt_id !== results.attempt_id &&
          results.selected_attempt_id !== null ? (
            <span className="text-xs text-slate-600">
              Another attempt scored higher and is selected.
            </span>
          ) : null}
        </div>
      ) : null}
      {failingTests.length > 0 ? (
        <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900">
          <p className="font-medium">
            {failingTests.length} of {results.tests.length}{" "}
            {results.tests.length === 1 ? "test" : "tests"} not passing
          </p>
          <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
            {failingTests.map(({ test, index }) => (
              <li key={`${test.id}-${index}`} className="min-w-0">
                <a
                  href={`#attempt-${attemptId}-test-${index}`}
                  onClick={() => jumpToTest(index)}
                  className="inline-block min-h-6 min-w-6 max-w-full break-words underline decoration-red-800 underline-offset-2 [overflow-wrap:anywhere] hover:text-red-950 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-800"
                >
                  {test.name}{" "}
                  <span className="sr-only">in attempt {attemptNumber}</span>
                </a>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {results.tests.length > 0 ? (
        <ul className="space-y-2">
          {results.tests.map((t, i) => {
            const testRecord = t as Record<string, unknown>;
            const requestSummaries = (t.regrade_requests ??
              []) as StudentRegradeRequestSummary[];
            const topLevelFields = Object.entries(testRecord).filter(
              ([key, value]) =>
                ![
                  "id",
                  "name",
                  "kind",
                  "points",
                  "status",
                  "score",
                  "passed",
                  "cases",
                  "regrade_requests",
                  "target_function",
                ].includes(key) &&
                (!TEST_LEVEL_DETAIL_KEYS.has(key) ||
                  (t.kind === "unit_test" && hasTestLevelDetail(value))),
            );
            const cases = (t.cases ?? []) as Record<string, unknown>[];
            const testRef = typeof t.id === "string" && t.id ? t.id : null;
            const showDisputeControls =
              testRef !== null &&
              (disputing === `test:${testRef}` ||
                hasRegradeRequestContent(requestSummaries, canDispute()));
            return (
              <li key={i} className="rounded border border-slate-200">
                <button
                  type="button"
                  id={`attempt-${attemptId}-test-${i}`}
                  ref={(element) => {
                    if (element) {
                      testTriggerRefs.current.set(i, element);
                    } else {
                      testTriggerRefs.current.delete(i);
                    }
                  }}
                  onClick={() => setOpenRun(openRun === i ? null : i)}
                  className="flex w-full cursor-pointer flex-wrap items-center justify-between gap-2 rounded-t px-3 py-2 text-left text-sm hover:bg-slate-50"
                  aria-expanded={openRun === i}
                >
                  <span className="flex min-w-0 items-center gap-2 font-medium">
                    <ExpansionChevron open={openRun === i} />
                    <span>
                      {t.kind === "function" && t.target_function
                        ? `${t.name} - calling function ${t.target_function}`
                        : t.name}
                    </span>
                  </span>
                  <span className="text-xs text-slate-600">
                    <span
                      className={`mr-2 rounded px-1.5 py-0.5 font-medium ${
                        t.passed
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-red-100 text-red-800"
                      }`}
                    >
                      {t.passed ? "Passed" : "Failed"}
                    </span>
                    {t.score}
                    {t.points ? ` / ${formatPoints(t.points)}` : ""}
                  </span>
                </button>
                {showDisputeControls && testRef !== null ? (
                  <div className="px-3 pb-2">
                    {disputeControls(
                      "test",
                      testRef,
                      t.name,
                      requestSummaries,
                      formatScoreOutOf(t.score, t.points),
                    )}
                  </div>
                ) : null}
                {openRun === i ? (
                  <div className="space-y-2 border-t border-slate-100 px-3 py-2 text-xs">
                    {topLevelFields.map(([key, value]) => (
                      <FieldBlock key={key} label={key} value={value} />
                    ))}
                    {cases.length > 0 ? (
                      <ul className="space-y-2">
                        {cases.map((c, j) => {
                          const meta = [
                            typeof c.index === "number" ? `Case ${c.index + 1}` : null,
                            typeof c.name === "string" && c.name ? c.name : null,
                            typeof c.status === "string" ? c.status : null,
                            typeof c.error_code === "string" && c.error_code
                              ? c.error_code
                              : null,
                          ].filter(Boolean);
                          const fields = Object.entries(c).filter(
                            ([key]) => !CASE_META_KEYS.has(key),
                          );
                          return (
                            <li
                              key={j}
                              className="rounded bg-slate-50 p-2"
                            >
                              {meta.length > 0 ? (
                                <p className="mb-1 font-semibold text-slate-600">
                                  {meta.join(" · ")}
                                </p>
                              ) : null}
                              <div className="space-y-2">
                                {fields.map(([key, value]) => (
                                  <FieldBlock
                                    key={key}
                                    label={key}
                                    value={formatCaseDetailValue(
                                      key,
                                      value,
                                      t.kind,
                                      t.target_function,
                                      language,
                                    )}
                                  />
                                ))}
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    ) : null}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {results.manual.length > 0 ? (
        <ul className="space-y-2">
          {results.manual.map((m) => {
            const requestSummaries = (m.regrade_requests ??
              []) as StudentRegradeRequestSummary[];
            return (
              <li
                key={m.stable_key}
                className="space-y-2 rounded border border-slate-200 px-3 py-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span className="font-medium">{m.name}</span>
                  <span className="text-xs text-slate-600">
                    <span className="font-semibold text-slate-900">
                      {m.score ?? "—"}
                    </span>
                    {" / "}
                    {formatPoints(m.max_points)}
                  </span>
                </div>
                {m.comment ? (
                  <InstructorComment comment={m.comment} />
                ) : null}
                {disputeControls(
                  "criterion",
                  m.stable_key,
                  m.name,
                  requestSummaries,
                  m.score === null
                    ? null
                    : formatScoreOutOf(m.score, m.max_points),
                )}
              </li>
            );
          })}
        </ul>      ) : null}
      {results.released ? (
        <p className="text-xs text-slate-600">
          {results.regrade_requests_enabled && results.regrade_request_deadline
            ? `Regrade requests close ${formatDateTimeInTimeZone(results.regrade_request_deadline, results.time_zone)}`
            : "Regrade requests are closed"}
        </p>
      ) : null}
    </div>
  );
}

export function LearnerCodeProjectPage() {
  const { courseId, projectId } = useParams<{ courseId: string; projectId: string }>();
  const pid = projectId ? Number(projectId) : NaN;
  const observer = useObserverContext();

  const [project, setProject] = useState<LearnerProject | null>(null);
  usePageTitle(project ? `${project.assignment_name} — Project` : "Code project");
  const [attempts, setAttempts] = useState<LearnerAttempt[] | null>(null);
  const [expandedAttempts, setExpandedAttempts] = useState<number[]>([]);
  const [resultsByAttempt, setResultsByAttempt] = useState<
    Record<number, StudentAttemptResults>
  >({});
  const [annotationsByAttempt, setAnnotationsByAttempt] = useState<
    Record<number, StudentAnnotation[]>
  >({});
  const [loadingAttempts, setLoadingAttempts] = useState<number[]>([]);
  const [resultsErrors, setResultsErrors] = useState<Record<number, string>>({});
  const [error, setError] = useState<string | null>(null);
  const submissionTargets: FieldErrorTargets = {
    file: { id: "project-submission-files", label: "Source files" },
    requirements: { id: "project-requirements", label: "Additional dependencies" },
  };
  const {
    fieldErrors: submissionErrors,
    formError: submissionFormError,
    clearFieldError: clearSubmissionError,
    clearErrors: clearSubmissionErrors,
    applyApiError: applySubmissionApiError,
  } = useFormErrors("Submission failed.");
  const [submitting, setSubmitting] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [submissionLimits, setSubmissionLimits] = useState<
    AppConfig["code_project_submission_limits"] | null
  >(null);
  const [submissionLimitsFailed, setSubmissionLimitsFailed] = useState(false);
  const archiveEntries = useMemo(
    () => submissionArchiveEntries(files),
    [files],
  );
  const isSingleZip =
    files.length === 1 && files[0].name.toLowerCase().endsWith(".zip");
  const [requirements, setRequirements] = useState("");
  const [groupDoc, setGroupDoc] = useState<LearnerGroupDocument | null>(null);
  const [groupLoadError, setGroupLoadError] = useState<string | null>(null);
  const groupTargets: FieldErrorTargets = {
    enrollment_id: { id: "group-candidate", label: "Add a classmate" },
  };
  const {
    fieldErrors: groupErrors,
    formError: groupFormError,
    clearFieldError: clearGroupError,
    clearErrors: clearGroupErrors,
    applyApiError: applyGroupApiError,
  } = useFormErrors("Group update failed.");
  const [groupBusy, setGroupBusy] = useState(false);
  const [candidateId, setCandidateId] = useState("");
  const [confirmAddId, setConfirmAddId] = useState<number | null>(null);
  const [confirmRemoveId, setConfirmRemoveId] = useState<number | null>(null);
  const [groupNotice, setGroupNotice] = useState<string | null>(null);
  const [submitNotice, setSubmitNotice] = useState<string | null>(null);
  // Inline confirm keyboard contract (mirroring ConfirmAction): focus moves
  // to the confirm control when the prompt opens and back to the Remove
  // trigger on cancel; Escape cancels. After a completed removal the row is
  // gone, so focus lands on the group heading instead of the document body.
  const removeTriggerRefs = useRef(new Map<number, HTMLButtonElement>());
  const removeConfirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreRemoveFocusRef = useRef<number | null>(null);
  const addTriggerRef = useRef<HTMLButtonElement | null>(null);
  const addConfirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreAddFocusRef = useRef(false);
  const groupHeadingRef = useRef<HTMLHeadingElement | null>(null);
  useEffect(() => {
    if (confirmAddId !== null) {
      addConfirmRef.current?.focus();
    } else if (restoreAddFocusRef.current) {
      restoreAddFocusRef.current = false;
      addTriggerRef.current?.focus();
    }
  }, [confirmAddId]);
  useEffect(() => {
    if (confirmRemoveId !== null) {
      removeConfirmRef.current?.focus();
    } else if (restoreRemoveFocusRef.current !== null) {
      const id = restoreRemoveFocusRef.current;
      restoreRemoveFocusRef.current = null;
      removeTriggerRefs.current.get(id)?.focus();
    }
  }, [confirmRemoveId]);

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid)) return;
    try {
      const [projects, att] = await Promise.all([
        listLearnerProjects(courseId),
        listLearnerAttempts(courseId, pid),
      ]);
      setProject(projects.find((p) => p.id === pid) ?? null);
      setAttempts(att);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load project."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  useEffect(() => {
    let cancelled = false;
    void getAppConfig()
      .then((config) => {
        if (!cancelled) {
          setSubmissionLimits(config.code_project_submission_limits);
        }
      })
      .catch(() => {
        // Config display is helpful but must not hide a published project.
        // The upload endpoint remains authoritative if configuration is
        // temporarily unavailable, so fall back to static guidance rather
        // than a perpetual loading message.
        if (!cancelled) {
          setSubmissionLimitsFailed(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const loadGroup = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid)) return;
    try {
      setGroupDoc(await getLearnerProjectGroup(courseId, pid));
      setGroupLoadError(null);
    } catch (e) {
      // Groups are optional; a 404 means the feature is off for this
      // project or the caller lost eligibility — hide the section.
      if (e instanceof ApiError && e.status === 404) {
        setGroupDoc(null);
      } else {
        setGroupLoadError(errorDetail(e, "Failed to load group."));
      }
    }
  }, [courseId, pid]);

  useEffect(() => {
    if (project?.group_submissions) {
      void Promise.resolve().then(loadGroup);
    }
  }, [project?.group_submissions, loadGroup]);

  async function handleGroupAdd(enrollmentId: number) {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(enrollmentId)) return;
    setGroupBusy(true);
    clearGroupErrors();
    setGroupNotice(null);
    try {
      const added = await addLearnerGroupMember(courseId, pid, enrollmentId);
      setGroupDoc(added);
      setCandidateId("");
      setConfirmAddId(null);
      const addedName = added.group?.members.find((m) => m.enrollment_id === enrollmentId)?.name;
      setGroupNotice(addedName ? `${addedName} added to your group.` : "Member added to your group.");
      groupHeadingRef.current?.focus();
      await load();
    } catch (e) {
      applyGroupApiError(e, groupTargets, "Failed to add member.");
      void loadGroup();
    } finally {
      setGroupBusy(false);
    }
  }

  async function handleGroupRemove(enrollmentId: number) {
    if (!courseId || !Number.isInteger(pid)) return;
    setGroupBusy(true);
    clearGroupErrors();
    setGroupNotice(null);
    const removedName = groupDoc?.group?.members.find(
      (m) => m.enrollment_id === enrollmentId,
    )?.name;
    try {
      setGroupDoc(await removeLearnerGroupMember(courseId, pid, enrollmentId));
      setConfirmRemoveId(null);
      setGroupNotice(
        removedName
          ? `${removedName} removed from your group.`
          : "Member removed from your group.",
      );
      groupHeadingRef.current?.focus();
      await load();
    } catch (e) {
      applyGroupApiError(e, groupTargets, "Failed to remove member.");
      // Keep the confirm open on failure so focus stays on the Confirm
      // control and the member can retry or cancel out with Keep.
      void loadGroup();
    } finally {
      setGroupBusy(false);
    }
  }

  // Tick so the cooldown notice/button state expires without a reload.
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    tick();
    const timer = setInterval(tick, 30_000);
    return () => clearInterval(timer);
  }, []);

  const projectDueAt = project?.due_at ?? null;
  useEffect(() => {
    if (projectDueAt === null) return;
    const dueTime = new Date(projectDueAt).getTime();
    if (!Number.isFinite(dueTime)) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      const remaining = dueTime - Date.now() + 1;
      if (remaining <= 0) {
        setNow(Date.now());
        return;
      }
      timer = setTimeout(schedule, Math.min(remaining, 86_400_000));
    };
    schedule();
    return () => {
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [projectDueAt]);

  // Load results + annotations for an attempt on explicit expansion. Each
  // attempt owns its loading/error/result state so several panels can stay
  // open and independently recover when learners compare attempts.
  const loadAttemptDetails = useCallback(
    (attemptId: number) => {
      if (!courseId || !Number.isInteger(pid)) return;
      setLoadingAttempts((current) =>
        current.includes(attemptId) ? current : [...current, attemptId],
      );
      setResultsErrors((current) => {
        if (!(attemptId in current)) return current;
        const next = { ...current };
        delete next[attemptId];
        return next;
      });
      Promise.all([
        getLearnerAttemptResults(courseId, pid, attemptId),
        listLearnerAttemptAnnotations(courseId, pid, attemptId).catch(
          () => [] as StudentAnnotation[],
        ),
      ])
        .then(([res, ann]) => {
          setResultsByAttempt((current) => ({ ...current, [attemptId]: res }));
          setAnnotationsByAttempt((current) => ({ ...current, [attemptId]: ann }));
        })
        .catch((e) => {
          setResultsErrors((current) => ({
            ...current,
            [attemptId]: errorDetail(e, "Failed to load results."),
          }));
        })
        .finally(() => {
          setLoadingAttempts((current) => current.filter((id) => id !== attemptId));
        });
    },
    [courseId, pid],
  );

  function selectAttempt(attemptId: number) {
    const isExpanded = expandedAttempts.includes(attemptId);
    setExpandedAttempts((current) =>
      current.includes(attemptId)
        ? current.filter((id) => id !== attemptId)
        : [...current, attemptId],
    );
    if (!isExpanded && !loadingAttempts.includes(attemptId)) {
      loadAttemptDetails(attemptId);
    }
  }

  // After a dispute is filed, patch the loaded results doc so the item
  // shows its pending status without a refetch (ADR 0071).
  const onRequestFiled = useCallback(
    (
      filedAttemptId: number,
      kind: "test" | "criterion",
      ref: string,
      summary: StudentRegradeRequestSummary,
    ) => {
      setResultsByAttempt((current) => {
        // A dispute POST can resolve after the learner switched attention to
        // another attempt; test refs repeat across attempts, so only patch
        // the attempt the request was actually filed on.
        const data = current[filedAttemptId];
        if (!data) return current;
        return {
          ...current,
          [filedAttemptId]: {
            ...data,
            tests: data.tests.map((t) =>
              kind === "test" && t.id === ref
                ? {
                    ...t,
                    regrade_requests: [
                      ...((t.regrade_requests as
                        | StudentRegradeRequestSummary[]
                        | undefined) ?? []),
                      summary,
                    ],
                  }
                : t,
            ),
            manual: data.manual.map((m) =>
              kind === "criterion" && m.stable_key === ref
                ? {
                    ...m,
                    regrade_requests: [
                      ...((m.regrade_requests as
                        | StudentRegradeRequestSummary[]
                        | undefined) ?? []),
                      summary,
                    ],
                  }
                : m,
            ),
          },
        };
      });
    },
    [],
  );

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!courseId || !Number.isInteger(pid) || files.length === 0 || submitting) return;
    setSubmitting(true);
    clearSubmissionErrors();
    setSubmitNotice(null);
    try {
      if (submissionLimits && files.length > submissionLimits.max_archive_members) {
        throw new ApiError(400, {
          code: "validation_error",
          detail: "The selected files exceed the archive entry limit.",
          field_errors: {
            file: [
              `This selection contains ${files.length} entries; the limit is ${submissionLimits.max_archive_members} ${submissionLimits.max_archive_members === 1 ? "entry" : "entries"}, including folders. Remove files/folders or upload a smaller ZIP.`,
            ],
          },
          request_id: "",
        });
      }
      const archive = await buildSubmissionArchive(files);
      if (submissionLimits && archive.size > submissionLimits.max_upload_bytes) {
        throw new ApiError(400, {
          code: "validation_error",
          detail: "The project archive exceeds the upload limit.",
          field_errors: {
            file: [
              `This archive is ${formatBytes(archive.size)}; the limit is ${formatBytes(submissionLimits.max_upload_bytes)}. Remove large files or choose a smaller ZIP.`,
            ],
          },
          request_id: "",
        });
      }
      const attempt = await submitLearnerAttempt(
        courseId,
        pid,
        archive,
        requirements || undefined,
      );
      setFiles([]);
      setRequirements("");
      setSubmitNotice(
        `Submission received — attempt ${attempt.id} is being graded. Results appear in the attempts list.`,
      );
      // Expansion remains an explicit learner action, including immediately
      // after submitting; opening the new row here would move a lot of output
      // under the user's current focus position without warning.
      await load();
    } catch (err) {
      applySubmissionApiError(err, submissionTargets, "Submission failed.");
    } finally {
      setSubmitting(false);
    }
  }

  if (error && !project) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!project) {
    if (attempts === null) {
      return <LoadingState label="Loading project…" />;
    }
    return (
      <EmptyState
        title="Project unavailable"
        description="This project is not published or is not available to you."
        action={
          <Link
            to={learnerCourseworkPath(courseId ?? "")}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
          >
            Back to coursework
          </Link>
        }
      />
    );
  }
  if (!attempts || now === null) {
    return <LoadingState label="Loading project…" />;
  }

  const lang = getLanguageUi(project.language);
  const currentTime = now;
  const availability = projectSubmissionAvailability(project, currentTime);
  const canSubmit = availability.canSubmit;
  const showSubmissionForm =
    availability.state === "open" || availability.state === "cooldown";
  const onCooldown = availability.state === "cooldown";
  const tz = project?.time_zone ?? null;
  const dueLabel = project.due_at
    ? `Due ${formatDateTimeInTimeZone(project.due_at, tz)}` +
      (project.allow_late_submissions ? " (late submissions accepted)" : "")
    : null;
  const attemptsLabel =
    project.attempt_limit === null
      ? "Unlimited attempts"
      : project.attempts_remaining === 0
        ? `All ${formatAttempts(project.attempt_limit)} used`
        : `${project.attempts_remaining} of ${formatAttempts(project.attempt_limit)} remaining`;
  const groupAtMax =
    groupDoc?.group != null &&
    groupDoc.group_max_size !== null &&
    groupDoc.group.members.length >= groupDoc.group_max_size;
  const submissionUnavailableReason =
    availability.reason ?? "This project is not currently accepting submissions.";

  return (
    <div className="space-y-8">
      <div>
        <div className="flex items-center gap-2">
          <h1 className="mt-2 text-2xl font-bold">{project.assignment_name}</h1>
          <HelpLink slug="code-projects-learner" />
        </div>
        <p className="text-sm text-slate-600">
          {[dueLabel, attemptsLabel].filter(Boolean).join(" · ")}
        </p>
        {onCooldown ? (
          <p className="mt-1 text-sm text-amber-700">
            On cooldown — you can submit again after{" "}
            {project.cooldown_until
              ? formatDateTimeInTimeZone(project.cooldown_until, tz)
              : ""}
            .
          </p>
        ) : null}
        {project.description.trim() ? (
          <div className="mt-4 max-w-3xl rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm">
            <AnnotationMarkdown text={project.description} />
          </div>
        ) : null}
      </div>

      {project.group_submissions && groupDoc?.enabled ? (
        <section
          aria-labelledby="group-heading"
          className="rounded-lg border border-slate-200 bg-white p-6"
        >
          <h2 id="group-heading" ref={groupHeadingRef} tabIndex={-1} className="text-lg font-semibold focus:outline-2 focus:outline-sky-600">
            Your group
          </h2>
          {/* Persistently mounted live region: text updates in place so
              screen readers reliably announce group changes. */}
          <StatusText
            tone="polite"
            className={`mt-1 text-sm font-medium empty:m-0 ${
              groupBusy ? "text-slate-700" : "text-emerald-700"
            }`}
          >
            {groupBusy ? "Updating group membership…" : groupNotice ?? ""}
          </StatusText>
          <p className="mt-1 text-sm text-slate-600">
            Groups of up to {groupDoc.group_max_size ?? "—"} submit together: every member
            sees the shared attempts, and attempt limits apply to the group.
          </p>
          {groupDoc.group ? (
            <>
              <ul className="mt-3 space-y-1">
                {groupDoc.group.members.map((m) => (
                  <li
                    key={m.enrollment_id}
                    className="flex items-center justify-between text-sm"
                  >
                    <span>
                      {m.name}
                      {m.enrollment_id === groupDoc.enrollment_id ? (
                        <span className="ml-1 text-xs text-slate-600">(you)</span>
                      ) : null}
                    </span>
                    {!observer && m.enrollment_id !== groupDoc.enrollment_id ? (
                      confirmRemoveId === m.enrollment_id ? (
                        <span
                          className="flex flex-wrap items-center gap-2 text-xs"
                          onKeyDown={(event) => {
                            if (event.key === "Escape" && !groupBusy) {
                              restoreRemoveFocusRef.current = m.enrollment_id;
                              setConfirmRemoveId(null);
                            }
                          }}
                        >
                          <span
                            id={`project-group-remove-copy-${m.enrollment_id}`}
                            className="text-red-700"
                          >
                            Remove {m.name}? They will lose access to shared attempts they didn’t
                            submit. If they submitted an attempt before leaving, they keep the
                            group’s grade; otherwise the group result no longer includes them. To
                            leave yourself, ask a teammate or course staff to remove you.
                          </span>
                          <Button variant="textDanger" size="sm"
                            ref={removeConfirmRef}
                            type="button"
                            disabled={groupBusy}
                            aria-describedby={`project-group-remove-copy-${m.enrollment_id}`}
                            onClick={() => {
                              void handleGroupRemove(m.enrollment_id);
                            }}
                          >
                            {groupBusy ? "Removing…" : "Confirm"}
                          </Button>
                          <Button variant="subtle" size="sm"
                            type="button"
                            disabled={groupBusy}
                            onClick={() => {
                              restoreRemoveFocusRef.current = m.enrollment_id;
                              setConfirmRemoveId(null);
                            }}
                          >
                            Keep
                          </Button>
                        </span>
                      ) : (
                        <Button variant="textDanger" size="xs"
                          type="button"
                          ref={(el) => {
                            if (el) removeTriggerRefs.current.set(m.enrollment_id, el);
                            else removeTriggerRefs.current.delete(m.enrollment_id);
                          }}
                          disabled={groupBusy}
                          onClick={() => setConfirmRemoveId(m.enrollment_id)}
                          aria-label={`Remove ${m.name}`}
                          aria-expanded={confirmRemoveId === m.enrollment_id}
                        >
                          Remove
                        </Button>
                      )
                    ) : null}
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-slate-600">
                You can’t leave this group yourself. Ask another member or course staff to remove
                you; contact course staff if a submitted group needs a membership correction.
              </p>
            </>
          ) : (
            <p className="mt-3 text-sm text-slate-600">
              You are not in a group — submissions are individual.
            </p>
          )}
          {!observer && groupDoc.candidates.length > 0 ? (
            <div className="mt-3 flex items-end gap-2">
              <div className="flex-1">
                <label htmlFor="group-candidate" className="block text-sm font-medium">
                  Add a classmate
                </label>
                <select
                  id="group-candidate"
                  value={candidateId}
                  onChange={(e) => {
                    setCandidateId(e.target.value);
                    clearGroupError("enrollment_id");
                    // Changing the candidate invalidates an open confirmation
                    // (its copy names the previous choice). Focus stays in
                    // the select — no restoration needed.
                    setConfirmAddId(null);
                  }}
                  {...fieldErrorProps("group-candidate", groupErrors.enrollment_id)}
                  disabled={groupBusy || groupAtMax}
                  className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
                >
                  <option value="">Select a student…</option>
                  {groupDoc.candidates.map((c) => (
                    <option key={c.enrollment_id} value={c.enrollment_id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <FieldErrors id="group-candidate" messages={groupErrors.enrollment_id} />
              </div>
              {confirmAddId === null ? (
                <Button
                  variant="primary"
                  size="md"
                  type="button"
                  ref={addTriggerRef}
                  disabled={groupBusy || candidateId === "" || groupAtMax}
                  onClick={() => setConfirmAddId(Number(candidateId))}
                >
                  {groupDoc.group ? "Add" : "Start group"}
                </Button>
              ) : (
                <span
                  className="flex flex-wrap items-center gap-2"
                  onKeyDown={(event) => {
                    if (event.key === "Escape" && !groupBusy) {
                      restoreAddFocusRef.current = true;
                      setConfirmAddId(null);
                    }
                  }}
                >
                  <span id="project-group-add-copy" className="basis-full text-xs text-slate-700">
                    Adding{" "}
                    {groupDoc.candidates.find((c) => c.enrollment_id === confirmAddId)?.name}{" "}
                    gives them access to this group’s shared attempts. Attempt numbering, limits,
                    and cooldowns apply to the whole group; current members share the selected
                    group result. If you need to leave, ask a teammate or course staff to remove
                    you.
                  </span>
                  <Button
                    variant="primary"
                    size="md"
                    type="button"
                    ref={addConfirmRef}
                    disabled={groupBusy}
                    aria-describedby="project-group-add-copy"
                    onClick={() => void handleGroupAdd(confirmAddId)}
                  >
                    {groupBusy ? "Adding…" : "Confirm add"}
                  </Button>
                  <Button
                    variant="subtle"
                    size="md"
                    type="button"
                    disabled={groupBusy}
                    onClick={() => {
                      restoreAddFocusRef.current = true;
                      setConfirmAddId(null);
                    }}
                  >
                    Cancel
                  </Button>
                </span>
              )}
            </div>
          ) : null}
          {groupAtMax ? (
            <p className="mt-2 text-xs text-slate-600">
              This group is full ({groupDoc.group?.members.length ?? 0}/
              {groupDoc.group_max_size}).
            </p>
          ) : null}
          {!groupDoc.group ? (
            <p className="mt-2 text-xs text-slate-600">
              Starting a group makes the selected classmate a member. Everyone in the group can
              see shared attempts, and the group shares attempt numbering, limits, and cooldowns.
            </p>
          ) : null}
          <FieldErrorSummary errors={groupErrors} targets={groupTargets} />
          <FormError message={groupFormError ?? groupLoadError} className="mt-2 text-sm text-red-700" />
        </section>
      ) : null}

      <section
        aria-labelledby="submit-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="submit-heading" className="text-lg font-semibold">
          Submit your work
        </h2>
        {showSubmissionForm && !observer ? (
          <>
            <p className="mt-1 text-sm text-slate-600">
              Upload your project files or a zip archive. Multiple files are bundled
              automatically. Choosing files does not upload them — use Submit to
              save the attempt. Results appear below after grading completes and your
              instructor releases them.
            </p>
            {/* Persistently mounted live region: text updates in place so
                screen readers reliably announce the submission receipt. */}
            <StatusText tone="polite" className="mt-1 text-sm font-medium text-emerald-700 empty:m-0">
              {submitNotice ?? ""}
            </StatusText>
            <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-3">
              <FieldErrorSummary errors={submissionErrors} targets={submissionTargets} />
              <FormError message={submissionFormError} className="text-sm text-red-700" />
              <div className="rounded-md bg-slate-50 p-3 text-sm text-slate-700">
                {submissionLimits ? (
                  <>
                    <p className="font-medium">Submission limits for this server</p>
                    <p className="mt-1">
                      Upload up to {formatBytes(submissionLimits.max_upload_bytes)}; at most{" "}
                      {submissionLimits.max_archive_members} archive entries (folders count),
                      {` ${formatBytes(submissionLimits.max_file_bytes)} per extracted file, and `}
                      {`${formatBytes(submissionLimits.max_total_uncompressed_bytes)} total extracted.`}
                    </p>
                  </>
                ) : submissionLimitsFailed ? (
                  <p>
                    The server's submission limits could not be loaded. Your upload will be
                    validated when you submit; if it is too large, choose a smaller ZIP or
                    remove large files.
                  </p>
                ) : (
                  <p>Loading the current submission limits…</p>
                )}
              </div>
              <div>
                <span className="block text-sm font-medium">Source files</span>
                <p className="mt-1 text-sm text-slate-600">
                  Choose a project folder or ZIP to preserve directories. A normal
                  multi-file selection adds files at the archive root.
                </p>
                <div className="mt-2 flex flex-wrap gap-3">
                  <FilePicker
                    multiple
                    ariaLabel="Source files or zip archive"
                    label="Choose files or zip archive"
                    fileName={
                      files.length === 1
                        ? files[0].name
                        : files.length > 1
                          ? `${files.length} files selected`
                          : null
                    }
                    onChange={(chosen) => {
                      setFiles(chosen);
                      clearSubmissionError("file");
                    }}
                    ariaDescribedby={submissionErrors.file ? "project-submission-files-error" : undefined}
                    ariaInvalid={Boolean(submissionErrors.file)}
                  />
                  <FilePicker
                    multiple
                    directory
                    ariaLabel="Project folder"
                    label="Choose project folder"
                    onChange={(chosen) => {
                      setFiles(chosen);
                      clearSubmissionError("file");
                    }}
                    ariaDescribedby={submissionErrors.file ? "project-submission-files-error" : undefined}
                    ariaInvalid={Boolean(submissionErrors.file)}
                  />
                </div>
                {files.length > 0 && isSingleZip ? (
                  <div className="mt-3 rounded-md border border-slate-200 p-3">
                    <p className="text-sm font-medium">Archive preview</p>
                    <p className="mt-1 text-sm text-slate-700">
                      <code>{files[0].name}</code> is uploaded unchanged, so the folder
                      structure inside the ZIP is preserved.
                    </p>
                  </div>
                ) : null}
                {files.length > 0 && !isSingleZip ? (
                  <div className="mt-3 rounded-md border border-slate-200 p-3">
                    <p className="text-sm font-medium">
                      Archive preview ({archiveEntries.length}{" "}
                      {archiveEntries.length === 1 ? "file" : "files"})
                    </p>
                    {archiveEntries.length > 1 &&
                    archiveEntries.every((entry) => !entry.hasRelativePath) ? (
                      <p className="mt-1 text-sm text-amber-800">
                        These files will be placed flat at the archive root. To keep folders,
                        choose the project folder or upload a ZIP.
                      </p>
                    ) : null}
                    {archiveEntries.some((entry) => entry.renamedForDuplicate) ? (
                      <p className="mt-1 text-sm text-slate-600">
                        Repeated archive paths are renamed with a number, such as{" "}
                        <code>main (2).py</code>, so no selected file is overwritten.
                      </p>
                    ) : null}
                    <ul className="mt-2 list-inside list-disc break-all text-sm text-slate-700">
                      {archiveEntries.slice(0, 8).map((entry, index) => (
                        <li key={`${entry.path}-${index}`}>
                          <code>{entry.path}</code>
                        </li>
                      ))}
                    </ul>
                    {archiveEntries.length > 8 ? (
                      <p className="mt-1 text-sm text-slate-600">
                        And {archiveEntries.length - 8} more files.
                      </p>
                    ) : null}
                  </div>
                ) : null}
                <FieldErrors id="project-submission-files" messages={submissionErrors.file} />
              </div>
              {lang.supportsDependencies && project.allow_student_dependencies ? (
                <div>
                  <label htmlFor="project-requirements" className="block text-sm font-medium">
                    Additional {lang.dependencyLabel} (optional)
                  </label>
                  <textarea
                    id="project-requirements"
                    value={requirements}
                    onChange={(e) => {
                      setRequirements(e.target.value);
                      clearSubmissionError("requirements");
                    }}
                    {...fieldErrorProps("project-requirements", submissionErrors.requirements)}
                    rows={3}
                    className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
                    placeholder={lang.requirementsPlaceholder}
                  />
                  <FieldErrors id="project-requirements" messages={submissionErrors.requirements} />
                </div>
              ) : null}
              <Button
                variant="primary"
                size="lg"
                type="submit"
                disabled={files.length === 0 || submitting || onCooldown}
              >
                {submitting ? "Submitting…" : "Submit"}
              </Button>
            </form>
          </>
        ) : (
          <p className="mt-1 text-sm text-slate-600">
            {observer ? "Observer mode is read-only — submissions are unavailable." : submissionUnavailableReason}
          </p>
        )}
      </section>

      <section aria-labelledby="attempts-heading" className="space-y-4">
        <h2 id="attempts-heading" className="text-lg font-semibold">
          Your attempts
        </h2>
        {attempts.length === 0 ? (
          <EmptyState
            title="No submissions yet"
            description={
              canSubmit && !observer
                ? "Submit your source files above to get started."
                : submissionUnavailableReason
            }
          />
        ) : (
          <ul className="space-y-3">
            {attempts.map((a) => (
              <li key={a.id} className="rounded-lg border border-slate-200 bg-white">
                <button
                  type="button"
                  onClick={() => selectAttempt(a.id)}
                  className="flex w-full cursor-pointer flex-wrap items-center justify-between gap-2 rounded-t-lg px-4 py-3 text-left hover:bg-slate-50"
                  aria-expanded={expandedAttempts.includes(a.id)}
                >
                  <span className="flex min-w-0 items-center gap-2 font-medium">
                    <ExpansionChevron open={expandedAttempts.includes(a.id)} />
                    <span>
                      Attempt {a.attempt_number}
                      {a.group ? (
                        <span className="ml-2 text-xs font-normal text-slate-600">
                          group submission by {a.submitted_by_name}
                        </span>
                      ) : null}
                      {a.submitted_on_behalf ? (
                        <span className="ml-2 rounded bg-sky-100 px-1.5 py-0.5 text-xs font-medium text-sky-800">
                          Submitted by course staff
                        </span>
                      ) : null}
                      {a.selected_for_grade ? (
                        <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 text-xs font-medium text-emerald-800">
                          Selected for grade
                        </span>
                      ) : null}
                      <span className="ml-2 text-xs font-normal text-slate-600">
                        submitted {formatDateTimeInTimeZone(a.submitted_at, tz)}
                      </span>
                      <AttemptHeaderTotals attempt={a} />
                    </span>
                  </span>
                  <AttemptStateBadge state={a.state}>
                    {ATTEMPT_STATE_LABEL[a.state] ?? a.state}
                    {a.state === "failed" && a.failure_kind
                      ? ` (${a.failure_kind.replaceAll("_", " ")})`
                      : ""}
                  </AttemptStateBadge>
                </button>
                {expandedAttempts.includes(a.id) ? (
                  <div className="border-t border-slate-100 px-4 py-4">
                    <AttemptPanelContext attempt={a} />
                    {a.state === "failed" && a.failure_kind ? (
                      <div className="mb-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
                        <StatusText tone="assertive">
                          {FAILURE_COPY[a.failure_kind] ??
                            "This attempt could not be graded."}
                        </StatusText>
                        {a.failure_detail ? (
                          <pre
                            tabIndex={0}
                            role="group"
                            aria-label="Failure detail"
                            className="mt-2 max-h-64 overflow-auto rounded bg-white/70 p-2 text-xs whitespace-pre-wrap text-red-900"
                          >
                            {a.failure_detail}
                          </pre>
                        ) : null}
                      </div>
                    ) : null}
                    {resultsErrors[a.id] !== undefined ? (
                      <div className="mb-3">
                        <ErrorState
                          title="Could not load results"
                          detail={resultsErrors[a.id]}
                          onRetry={() => loadAttemptDetails(a.id)}
                        />
                      </div>
                    ) : null}
                    {resultsByAttempt[a.id] ? (
                      <>
                        <AttemptResults
                          results={resultsByAttempt[a.id]}
                          courseId={courseId!}
                          projectId={pid}
                          attemptId={a.id}
                          attemptNumber={a.attempt_number}
                          language={project?.language ?? ""}
                          isGroupAttempt={a.group != null}
                          onRequestFiled={onRequestFiled}
                        />
                        {resultsByAttempt[a.id].released ? (
                          <LearnerAttemptReview
                            courseId={courseId!}
                            projectId={pid}
                            attemptId={a.id}
                            annotations={annotationsByAttempt[a.id] ?? []}
                          />
                        ) : null}
                      </>
                    ) : loadingAttempts.includes(a.id) ? (
                      <LoadingState label="Loading results…" />
                    ) : null}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
