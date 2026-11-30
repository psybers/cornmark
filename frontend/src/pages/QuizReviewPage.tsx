import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getQuiz,
  getQuizExport,
  getQuizRelease,
  listQuizExports,
  reconcileQuizExport,
  retryQuizExport,
  startQuizExport,
  quizResponsesCsvUrl,
  type Quiz,
  type QuizExportBatch,
  type QuizExportBatchDetail,
  type QuizReleaseState,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { QuizReleaseControl } from "../components/QuizReleaseControl";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";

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

const BATCH_STATUS_LABEL: Record<string, string> = {
  pending: "Queued",
  running: "Running",
  succeeded: "Succeeded",
  partial: "Partially exported",
  failed: "Failed",
  cancelled: "Cancelled",
};

const ITEM_STATUS_LABEL: Record<string, string> = {
  pending: "Pending",
  sent: "Sent",
  accepted: "Accepted",
  failed: "Failed",
  uncertain: "Uncertain",
  not_sent: "Not sent",
};

function batchStatusClass(status: string): string {
  if (status === "succeeded")
    return "border-emerald-300 bg-emerald-50 text-emerald-800";
  if (status === "partial")
    return "border-amber-300 bg-amber-50 text-amber-800";
  if (status === "failed" || status === "cancelled")
    return "border-red-300 bg-red-50 text-red-800";
  return "border-sky-300 bg-sky-50 text-sky-800";
}

function outcomeSummary(counts: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const key of ["accepted", "failed", "uncertain", "not_sent", "pending", "sent"]) {
    const n = Number(counts[key] ?? 0);
    if (n > 0) parts.push(`${n} ${ITEM_STATUS_LABEL[key]?.toLowerCase() ?? key}`);
  }
  return parts.join(" · ") || "no items";
}

export function QuizReviewPage() {
  usePageTitle("Quiz review & export");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [courseName, setCourseName] = useState("");
  const [isStaff, setIsStaff] = useState(false);
  const [isInstructor, setIsInstructor] = useState(false);
  const [release, setRelease] = useState<QuizReleaseState | null>(null);
  const [exports, setExports] = useState<QuizExportBatch[] | null>(null);
  const [exportDetails, setExportDetails] = useState<
    Record<number, QuizExportBatchDetail | "loading" | null>
  >({});
  const [expandedExport, setExpandedExport] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionBusy, setActionBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c, rel, batches] = await Promise.all([
        getQuiz(courseId, qid),
        getCourse(courseId),
        getQuizRelease(courseId, qid),
        listQuizExports(courseId, qid),
      ]);
      setQuiz(q);
      setCourseName(c.name);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setIsInstructor(c.role === "instructor");
      setRelease(rel);
      setExports(batches);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load review data."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const refreshExports = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    setExports(await listQuizExports(courseId, qid));
  }, [courseId, qid]);

  const refreshExportDetail = useCallback(
    async (batchId: number) => {
      if (!courseId || Number.isNaN(qid)) return;
      setExportDetails((prev) => ({ ...prev, [batchId]: "loading" }));
      try {
        const detail = await getQuizExport(courseId, qid, batchId);
        setExportDetails((prev) => ({ ...prev, [batchId]: detail }));
      } catch {
        setExportDetails((prev) => ({ ...prev, [batchId]: null }));
      }
    },
    [courseId, qid],
  );

  const onStartExport = async () => {
    setBusy(true);
    setActionError(null);
    try {
      await startQuizExport(courseId, qid);
      await refreshExports();
    } catch (e) {
      setActionError(errorDetail(e, "Could not start the export."));
    } finally {
      setBusy(false);
    }
  };

  const onReconcile = async (batchId: number) => {
    if (actionBusy !== null) return;
    setActionBusy(batchId);
    setActionError(null);
    try {
      await reconcileQuizExport(courseId, qid, batchId);
      await refreshExports();
      if (expandedExport === batchId) await refreshExportDetail(batchId);
    } catch (e) {
      setActionError(errorDetail(e, "Reconciliation failed."));
    } finally {
      setActionBusy(null);
    }
  };

  const onRetry = async (batchId: number) => {
    if (actionBusy !== null) return;
    setActionBusy(batchId);
    setActionError(null);
    try {
      await retryQuizExport(courseId, qid, batchId);
      await refreshExports();
      if (expandedExport === batchId) await refreshExportDetail(batchId);
    } catch (e) {
      setActionError(errorDetail(e, "Retry failed."));
    } finally {
      setActionBusy(null);
    }
  };

  const toggleExportDetail = (batchId: number) => {
    setExpandedExport((prev) => {
      const next = prev === batchId ? null : batchId;
      if (next !== null && !exportDetails[next]) void refreshExportDetail(next);
      return next;
    });
  };

  if (error && !quiz) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz || exports === null || release === null) {
    return <LoadingState label="Loading review…" />;
  }

  const exportState = quiz.export;
  const canExport = isInstructor && exportState.released && exportState.destination !== null;
  const activeBatch = exports.some((b) => b.status === "pending" || b.status === "running");

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="quizzes" />
      <div>
        <Link
          to={`/courses/${courseId}/quizzes/${quiz.id}`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← {quiz.assignment_name}
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">Review &amp; export</h1>
          <a
            href={quizResponsesCsvUrl(courseId, quiz.id)}
            className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
          >
            Download responses CSV
          </a>
        </div>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {actionError ? (
        <p role="alert" className="text-sm text-red-700">
          {actionError}
        </p>
      ) : null}

      <section
        aria-labelledby="quiz-release-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <h2 id="quiz-release-heading" className="text-lg font-semibold">
          Grade release
        </h2>
        {isStaff ? (
          <QuizReleaseControl
            courseId={courseId}
            quizId={quiz.id}
            release={release}
            onChange={setRelease}
          />
        ) : null}
        {!release.released ? (
          <p className="text-xs text-slate-500">
            Learners see no scores until grades are released. Release is
            permanent.
          </p>
        ) : null}
      </section>

      <section
        aria-labelledby="quiz-export-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="quiz-export-heading" className="text-lg font-semibold">
            Canvas export
          </h2>
          {isInstructor ? (
            <button
              type="button"
              disabled={busy || activeBatch || !canExport}
              onClick={() => void onStartExport()}
              className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
              title={
                !exportState.released
                  ? "Release grades before exporting."
                  : exportState.destination === null
                    ? "This quiz's Canvas assignment is not linked to an LMS connection."
                    : undefined
              }
            >
              {busy ? "Starting…" : "Export grades to Canvas"}
            </button>
          ) : null}
        </div>
        <p className="text-sm text-slate-600">
          {exportState.destination
            ? `Destination: ${exportState.destination.name} (provider ${exportState.destination.provider})`
            : "No LMS destination — the linked Canvas assignment has no LMS connection."}
          {" · "}results revision {exportState.results_revision}
        </p>
        {!exportState.released ? (
          <p className="text-xs text-slate-500">
            Exports require released grades; every roster learner must be
            accounted for and all gradable responses scored.
          </p>
        ) : null}
        {!isInstructor ? (
          <p className="text-xs text-slate-500">
            Only instructors can start, reconcile, or retry exports.
          </p>
        ) : null}

        {exports.length === 0 ? (
          <EmptyState
            title="No exports yet"
            description="Exported grade totals and their Canvas outcomes will appear here."
          />
        ) : (
          <ul className="space-y-2">
            {exports.map((batch) => (
              <ExportBatchRow
                key={batch.id}
                batch={batch}
                detail={exportDetails[batch.id]}
                expanded={expandedExport === batch.id}
                isInstructor={isInstructor}
                actionBusy={actionBusy === batch.id}
                anyActionBusy={actionBusy !== null}
                onToggle={() => toggleExportDetail(batch.id)}
                onReconcile={() => void onReconcile(batch.id)}
                onRetry={() => void onRetry(batch.id)}
              />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function ExportBatchRow({
  batch,
  detail,
  expanded,
  isInstructor,
  actionBusy,
  anyActionBusy,
  onToggle,
  onReconcile,
  onRetry,
}: {
  batch: QuizExportBatch;
  detail: QuizExportBatchDetail | "loading" | null | undefined;
  expanded: boolean;
  isInstructor: boolean;
  actionBusy: boolean;
  anyActionBusy: boolean;
  onToggle: () => void;
  onReconcile: () => void;
  onRetry: () => void;
}) {
  const hasUncertain = Object.entries(batch.outcome_counts).some(
    ([k, v]) => k === "uncertain" && Number(v) > 0,
  );
  const hasFailed = Object.entries(batch.outcome_counts).some(
    ([k, v]) => k === "failed" && Number(v) > 0,
  );
  return (
    <li className="rounded border border-slate-200">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={expanded}
        className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-sm"
      >
        <span>
          <span className="font-medium">
            Export #{batch.id} — {formatDateTimeInTimeZone(batch.created_at, null)}
          </span>
          {batch.requested_by_email ? (
            <span className="ml-2 text-slate-500">by {batch.requested_by_email}</span>
          ) : null}
        </span>
        <span className="flex items-center gap-2">
          <span
            className={`rounded-full border px-2 py-0.5 text-xs ${batchStatusClass(batch.status)}`}
          >
            {BATCH_STATUS_LABEL[batch.status] ?? batch.status}
          </span>
          <span className="text-xs text-slate-500">
            {outcomeSummary(batch.outcome_counts)}
          </span>
          <span className="text-xs text-sky-700">{expanded ? "Hide" : "Details"}</span>
        </span>
      </button>
      {expanded ? (
        <div className="border-t border-slate-200 px-3 py-3 text-sm">
          {detail === undefined || detail === "loading" ? (
            <p className="text-slate-500">Loading…</p>
          ) : detail === null ? (
            <p className="text-slate-500">Could not load export details.</p>
          ) : (
            <div className="space-y-3">
              <p className="text-xs text-slate-500">
                Bound to results revision {detail.results_revision}
                {detail.job_status ? ` · job ${detail.job_status}` : ""}
                {detail.release_id ? ` · release #${detail.release_id}` : ""}
              </p>
              {isInstructor && (hasUncertain || hasFailed) ? (
                <div className="flex gap-2">
                  {hasUncertain ? (
                    <button
                      type="button"
                      disabled={actionBusy || anyActionBusy}
                      onClick={onReconcile}
                      className="rounded border border-sky-300 px-2 py-1 text-xs text-sky-800 hover:bg-sky-50 disabled:opacity-40"
                    >
                      {actionBusy ? "Reconciling…" : "Reconcile uncertain"}
                    </button>
                  ) : null}
                  {hasFailed ? (
                    <button
                      type="button"
                      disabled={actionBusy || anyActionBusy}
                      onClick={onRetry}
                      className="rounded border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50 disabled:opacity-40"
                    >
                      {actionBusy ? "Retrying…" : "Retry failed"}
                    </button>
                  ) : null}
                </div>
              ) : null}
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="py-1 pr-2 font-medium">Student</th>
                    <th className="py-1 pr-2 font-medium">Intended total</th>
                    <th className="py-1 pr-2 font-medium">Status</th>
                    <th className="py-1 font-medium">Error</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.items.map((item) => (
                    <tr key={item.id} className="border-b border-slate-100 last:border-0">
                      <td className="py-1 pr-2">{item.student_name}</td>
                      <td className="py-1 pr-2 tabular-nums">{item.intended_total}</td>
                      <td className="py-1 pr-2">
                        {ITEM_STATUS_LABEL[item.status] ?? item.status}
                      </td>
                      <td className="py-1 text-red-700">{item.error || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : null}
    </li>
  );
}
