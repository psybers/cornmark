import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { InlineRouterLink } from "../components/InlineLink";

import {
  acknowledgeAttempt,
  ApiError,
  getCourse,
  getGradingMatrix,
  getGradingProgress,
  getNextUngraded,
  reinstateSubmission,
  type GradingMatrix,
  type GradingProgress,
  type MatrixResultFilter,
  type MatrixRow,
  type MatrixStateFilter,
  type NextUngraded,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { MatrixPagination } from "../components/MatrixPagination";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ScrollRegion } from "../components/ScrollRegion";
import { StatusText } from "../components/StatusText";

function errorMessage(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

const STATE_FILTERS = [
  { value: "all", label: "All submissions" },
  { value: "submitted", label: "Submitted" },
  { value: "missing", label: "Missing" },
  { value: "excluded", label: "Excluded" },
  { value: "import_failed", label: "Import failed" },
  { value: "pending_replacement", label: "Pending replacement" },
];

const RESULT_FILTERS = [
  { value: "all", label: "Any grading state" },
  { value: "ungraded", label: "Has ungraded work" },
  { value: "graded", label: "Has graded" },
  { value: "complete", label: "Fully graded" },
];

const CELL_LABELS: Record<string, string> = {
  graded: "Graded",
  draft: "Draft",
  ungraded: "Ungraded",
  "n/a": "N/A",
};

// Light tints so the matrix scans at a glance: graded work blue,
// outstanding work red, anything else neutral.
const CELL_TINTS: Record<string, string> = {
  graded: "bg-sky-100 text-sky-900",
  ungraded: "bg-red-100 text-red-900",
};

function gradingHref(
  courseId: string,
  aid: number,
  row: MatrixRow,
  questionId: number | null,
): string {
  const base = `/courses/${courseId}/assignments/${aid}/grading/${row.version_id}`;
  return questionId ? `${base}?question=${questionId}` : base;
}

export function GradingMatrixPage() {
  usePageTitle("Grading");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const state = (searchParams.get("state") ?? "all") as MatrixStateFilter;
  const resultStatus = (searchParams.get("result_status") ??
    "all") as MatrixResultFilter;
  const page = Math.max(1, Number(searchParams.get("page") ?? "1") || 1);

  const [matrix, setMatrix] = useState<GradingMatrix | null>(null);
  const [progress, setProgress] = useState<GradingProgress | null>(null);
  const [canManage, setCanManage] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ n: number; text: string }>({
    n: 0,
    text: "",
  });
  const announce = useCallback((text: string) => {
    setNotice((a) => ({ n: a.n + 1, text }));
  }, []);

  const [busyId, setBusyId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [nextExhaustion, setNextExhaustion] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    try {
      const [m, course, p] = await Promise.all([
        getGradingMatrix(courseId, aid, {
          state,
          result_status: resultStatus,
          page,
        }),
        getCourse(courseId),
        // Progress is advisory — a failure must not block the matrix.
        getGradingProgress(courseId, aid).catch(() => null),
      ]);
      setMatrix(m);
      setProgress(p);
      setCanManage(course.role === "instructor");
      setError(null);
    } catch (e) {
      setError(errorMessage(e, "Failed to load the grading matrix."));
    } finally {
      setLoading(false);
    }
  }, [courseId, aid, state, resultStatus, page]);

  useEffect(() => {
    void Promise.resolve().then(() => {
      setLoading(true);
      void load();
    });
  }, [load]);

  function updateParams(patch: Record<string, string | null>) {
    const next = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === "" || v === "all") next.delete(k);
      else next.set(k, v);
    }
    setSearchParams(next);
  }

  async function goNextUngraded(questionId?: number) {
    if (!courseId || !aid) return;
    setNextExhaustion(null);
    try {
      const target: NextUngraded = await getNextUngraded(courseId, aid, questionId);
      if (target.exhausted) {
        const claimed = target.claimed_ungraded_count ?? 0;
        setNextExhaustion(
          claimed > 0
            ? `No unclaimed ungraded work remains. ${claimed} ungraded ${
                claimed === 1 ? "cell is" : "cells are"
              } currently claimed by other graders.`
            : questionId
              ? "All submissions are graded for this question."
              : "All submissions are fully graded.",
        );
        return;
      }
      const label = questionId
        ? `Next ungraded for this question: ${target.student_name}`
        : `Next ungraded: ${target.student_name} — ${target.question_title}`;
      announce(label);
      navigate(
        `/courses/${courseId}/assignments/${aid}/grading/${target.version_id}?question=${target.question_id}`,
      );
    } catch (e) {
      setActionError(errorMessage(e, "Failed to find the next ungraded submission."));
    }
  }

  async function mutate(row: MatrixRow, action: "reinstate" | "acknowledge") {
    if (!courseId || !aid) return;
    setBusyId(row.submission_id);
    setActionError(null);
    try {
      if (action === "reinstate") {
        await reinstateSubmission(courseId, aid, row.submission_id);
      } else {
        await acknowledgeAttempt(courseId, aid, row.submission_id);
      }
      announce(`${row.student_name}: ${action} applied.`);
      await load();
    } catch (e) {
      setActionError(
        e instanceof ApiError ? e.message : `${action} failed.`,
      );
    } finally {
      setBusyId(null);
    }
  }

  if (error && !matrix) return <ErrorState detail={error} onRetry={() => void load()} />;
  if (loading || !matrix) return <LoadingState label="Loading grading matrix…" />;

  const s = matrix.summary;
  const progressByQuestion = new Map(
    progress?.per_question.map((q) => [q.question_id, q]) ?? [],
  );
  const eligibleCount = progress?.eligible_version_count ?? 0;

  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="mt-1 text-2xl font-bold">Grading</h1>
          <HelpLink {...STAFF_HELP.gradingMatrix} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {s.eligible} gradable · {s.missing} missing · {s.excluded} excluded ·{" "}
          {s.import_failed} import failed · {s.pending_replacement} pending
          replacement · {s.leaf_question_count} questions
        </p>
        <p className="mt-1 text-xs text-slate-600">
          Next-ungraded skips questions with another grader’s active soft
          claim. Claims are advisory and never lock direct grading.
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="font-medium text-slate-700">Submission state</span>
          <select
            className="mt-1 block rounded border border-slate-300 px-2 py-1"
            value={state}
            onChange={(e) => updateParams({ state: e.target.value, page: "1" })}
          >
            {STATE_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="font-medium text-slate-700">Grading state</span>
          <select
            className="mt-1 block rounded border border-slate-300 px-2 py-1"
            value={resultStatus}
            onChange={(e) => updateParams({ result_status: e.target.value, page: "1" })}
          >
            {RESULT_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <Button
          variant="primary"
          size="md"
          type="button"
          onClick={() => void goNextUngraded()}
        >
          Next ungraded →
        </Button>
      </div>

      {actionError ? (
        <InlineError>{actionError}</InlineError>
      ) : null}
      <StatusText className="text-sm text-amber-800">{nextExhaustion}</StatusText>
      <p aria-live="polite" className="sr-only" data-testid="matrix-announcement">
        {notice.text}
      </p>

      {matrix.results.length === 0 ? (
        <EmptyState
          title="No submissions match"
          description="Adjust the filters or wait for submissions to arrive."
        />
      ) : (
        <ScrollRegion label="Grading matrix table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Student
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Status
                </th>
                {matrix.questions.map((q) => {
                  const pq = progressByQuestion.get(q.id);
                  const pct =
                    pq && eligibleCount > 0
                      ? (pq.graded / eligibleCount) * 100
                      : null;
                  return (
                    <th key={q.id} scope="col" className="px-3 py-2 text-left font-semibold">
                      <Button
                        variant="text"
                        size="xs"
                        aria-label={`Next ungraded for ${q.title}`}
                        title={`Next ungraded for ${q.title}`}
                        onClick={() => void goNextUngraded(q.id)}
                        className="block max-w-28 break-words text-left text-sm font-semibold"
                      >
                        {q.title}
                      </Button>
                      {matrix.supports_answer_groups ? (
                        <Link
                          to={`/courses/${courseId}/exams/${aid}/answer-groups?question=${q.id}`}
                          className="flex min-h-6 items-center text-xs font-normal text-slate-600 underline underline-offset-2 hover:text-slate-800"
                        >
                          Answer groups
                        </Link>
                      ) : null}
                      <span className="mt-1 flex items-center gap-1">
                        <span
                          role="progressbar"
                          aria-label={`${q.title} graded progress`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={
                            pct === null ? undefined : Math.round(pct)
                          }
                          title={
                            pq
                              ? `${pq.graded}/${eligibleCount} submissions graded`
                              : "Progress unavailable"
                          }
                          className="block h-1.5 min-w-8 flex-1 overflow-hidden rounded bg-slate-200"
                        >
                          <span
                            className="block h-full rounded bg-sky-700"
                            style={{ width: `${pct ?? 0}%` }}
                          />
                        </span>
                        <span className="text-[10px] font-normal tabular-nums text-slate-600">
                          {pq ? `${pq.graded}/${eligibleCount}` : "—"}
                        </span>
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {matrix.results.map((row) => (
                <MatrixRowView
                  key={row.submission_id}
                  row={row}
                  questions={matrix.questions}
                  courseId={courseId!}
                  aid={aid}
                  canManage={canManage}
                  busy={busyId === row.submission_id}
                  onAction={(action) => void mutate(row, action)}
                />
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}

      <MatrixPagination
        page={page}
        count={matrix.count}
        itemLabel="submissions"
        pageSize={matrix.page_size}
        onPageChange={(nextPage) => updateParams({ page: String(nextPage) })}
      />
    </div>
  );
}

function MatrixRowView({
  row,
  questions,
  courseId,
  aid,
  canManage,
  busy,
  onAction,
}: {
  row: MatrixRow;
  questions: GradingMatrix["questions"];
  courseId: string;
  aid: number;
  canManage: boolean;
  busy: boolean;
  onAction: (action: "reinstate" | "acknowledge") => void;
}) {
  const badges: string[] = [];
  if (row.state === "missing") badges.push("Missing");
  if (row.state === "excluded") badges.push("Excluded");
  if (row.import_error) badges.push("Import failed");
  if (row.pending_replacement) badges.push("Pending attempt");

  // Per-student graded fraction over the questions applicable to this
  // student's exam version (ADR 0058): "n/a" cells are excluded from
  // both numerator and denominator. Rows with no display version
  // (e.g. missing) have no cells — no bar.
  const cellValues = Object.values(row.cells);
  const gradedCount = cellValues.filter((c) => c === "graded").length;
  const applicableCount = cellValues.filter((c) => c !== "n/a").length;
  const hasCells = cellValues.length > 0;
  const rowPct =
    hasCells && applicableCount > 0 ? (gradedCount / applicableCount) * 100 : null;

  return (
    <tr className="border-b border-slate-100 last:border-0 align-top">
      <th scope="row" className="px-3 py-2 text-left font-normal">
        <div className="font-medium">
          {row.gradable && row.version_id !== null ? (
            <InlineRouterLink to={gradingHref(
                courseId,
                aid,
                row,
                row.first_ungraded_question_id,
              )}>
              {row.student_name}
            </InlineRouterLink>
          ) : (
            row.student_name
          )}
        </div>
      </th>
      <td className="px-3 py-2">
        {rowPct !== null ? (
          <span className="mt-1 flex items-center gap-1">
            <span
              role="progressbar"
              aria-label={`${row.student_name} graded progress`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(rowPct)}
              title={`${gradedCount}/${applicableCount} applicable questions graded`}
              className="block h-1.5 w-20 overflow-hidden rounded bg-slate-200"
            >
              <span
                className="block h-full rounded bg-sky-700"
                style={{ width: `${rowPct}%` }}
              />
            </span>
            <span className="text-[10px] tabular-nums text-slate-600">
              {gradedCount}/{applicableCount}
            </span>
          </span>
        ) : null}
        <div className="text-xs text-slate-600">
          {badges.map((b) => (
            <span
              key={b}
              className="mr-1 inline-block rounded bg-slate-100 px-1.5 py-0.5"
            >
              {b}
            </span>
          ))}
          {row.attempt !== null && row.attempt > 1
            ? `attempt ${row.attempt}`
            : ""}
        </div>
        {row.state === "excluded" && row.excluded_reason ? (
          <div className="text-xs text-slate-600">
            Reason: {row.excluded_reason}
            {row.excluded_by_email ? ` — ${row.excluded_by_email}` : ""}
          </div>
        ) : null}
        {!row.gradable && row.ungradable_reason ? (
          <div className="text-xs text-slate-600">
            Not gradable: {row.ungradable_reason.replaceAll("_", " ")}
          </div>
        ) : null}
        {row.import_error ? (
          <div className="text-xs text-red-700">{row.import_error}</div>
        ) : null}
        {canManage &&
        (row.pending_replacement || row.state === "excluded") ? (
          <div className="mt-1 flex flex-wrap gap-1">
            {row.pending_replacement ? (
              <Button variant="secondary" size="xs" className="border-sky-300 text-sky-800 hover:bg-sky-50"
                disabled={busy}
                onClick={() => onAction("acknowledge")}
              >
                Acknowledge attempt
              </Button>
            ) : null}
            {row.state === "excluded" ? (
              <Button variant="secondary" size="xs"
                disabled={busy}
                onClick={() => onAction("reinstate")}
              >
                Reinstate
              </Button>
            ) : null}
          </div>
        ) : null}
      </td>
      {questions.map((q) => {
        const cell = row.cells[String(q.id)];
        // "n/a" marks a question absent from this student's exam version
        // (ADR 0058): rendered read-only, never linked into the workspace.
        const isNA = cell === "n/a";
        // Preserved history (e.g. excluded rows) renders read-only;
        // only gradable rows link into the workspace.
        const notApplicable = cell === undefined || isNA;
        const linked =
          !notApplicable && row.gradable && row.version_id !== null;
        const tint = isNA ? "text-slate-600" : (CELL_TINTS[cell ?? ""] ?? "");
        return (
          <td key={q.id} className="px-3 py-2 align-middle">
            {notApplicable ? (
              <span
                className="inline-block rounded px-2 py-0.5 text-xs font-medium text-slate-600"
                data-cell-status={cell}
              >
                N/A
              </span>
            ) : linked ? (
              <Link
                to={gradingHref(courseId, aid, row, q.id)}
                aria-label={`Grade ${row.student_name}, ${q.title} — currently ${CELL_LABELS[cell ?? "ungraded"] ?? cell}`}
                className={`inline-block rounded px-2 py-0.5 text-xs font-medium underline underline-offset-2 ${tint || "text-sky-800"}`}
                data-cell-status={cell}
              >
                {CELL_LABELS[cell ?? "ungraded"] ?? cell}
              </Link>
            ) : (
              <>
                <span
                  className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${tint || "text-slate-600"}`}
                  data-cell-status={cell}
                  title="Historical result — this submission is not gradable"
                >
                  {CELL_LABELS[cell ?? "ungraded"] ?? cell}
                </span>
                <div className="mt-0.5 text-[10px] text-slate-600">
                  historical — not gradable
                </div>
              </>
            )}
          </td>
        );
      })}
    </tr>
  );
}
