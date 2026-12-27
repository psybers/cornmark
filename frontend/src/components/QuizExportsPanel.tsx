import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  getQuizExport,
  listQuizExports,
  reconcileQuizExport,
  retryQuizExport,
  quizResponsesCsvUrl,
  startQuizExport,
  type Quiz,
  type QuizExportBatch,
  type QuizExportBatchDetail,
  type QuizExportItem,
  type QuizReviewReadiness,
} from "../api/client";
import { ConfirmAction } from "./ConfirmAction";
import { ExportItemStatusBadge } from "./StatusBadge";
import { InlineError, LoadingState } from "./states";
import { formatLocalDateTime } from "../lib/timezone";
import { Button } from "./Button";
import { formatPoints } from "../lib/points";
import { InlineLink, InlineRouterLink } from "./InlineLink";
import { ScrollRegion } from "./ScrollRegion";
import { exportItemNeedsAction, filterExportItems } from "../lib/exportTriage";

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

function ExportBatchRow({
  courseId,
  quizId,
  batch,
  canExport,
  onChanged,
}: {
  courseId: string;
  quizId: number;
  batch: QuizExportBatch;
  canExport: boolean;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<QuizExportBatchDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [onlyNeedsAction, setOnlyNeedsAction] = useState(false);

  async function toggle() {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (detail) return;
    try {
      setDetail(await getQuizExport(courseId, quizId, batch.id));
    } catch (e) {
      setError(errorDetail(e, "Failed to load export batch."));
    }
  }

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      setDetail(await getQuizExport(courseId, quizId, batch.id));
      onChanged();
    } catch (e) {
      setError(errorDetail(e, "Export action failed."));
    } finally {
      setBusy(false);
    }
  }

  // An expanded batch keeps polling while its job or items are still in
  // flight so outcomes appear without collapse/reopen. UNCERTAIN items
  // are not polled — they only move via an explicit reconcile.
  const detailInFlight =
    open &&
    (batch.status === "pending" ||
      batch.status === "running" ||
      (detail?.items ?? []).some(
        (i) => i.status === "pending" || i.status === "sent",
      ));
  useEffect(() => {
    if (!detailInFlight) return;
    const timer = window.setInterval(() => {
      void getQuizExport(courseId, quizId, batch.id)
        .then(setDetail)
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [detailInFlight, courseId, quizId, batch.id]);

  // Backend rules: reconcile only touches UNCERTAIN items, retry only
  // FAILED ones (NOT_SENT is terminal, PENDING/SENT are in flight).
  const hasRetryable = detail?.items.some((i) => i.status === "failed");
  const hasUncertain = detail?.items.some((i) => i.status === "uncertain");
  const actionCount = detail?.items.filter(exportItemNeedsAction).length ?? 0;
  const visibleItems = detail ? filterExportItems(detail.items, onlyNeedsAction) : [];

  return (
    <li className="border-b border-slate-100 px-4 py-3 last:border-b-0">
      <button
        type="button"
        onClick={() => void toggle()}
        className="flex w-full flex-wrap items-center justify-between gap-2 text-left"
        aria-expanded={open}
      >
        <span className="text-sm font-medium text-slate-800">
          Batch #{batch.id} — results revision {batch.results_revision}
          {batch.needs_reexport_count > 0 ? (
            <span className="ml-2 rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
              {batch.needs_reexport_count} need re-export
            </span>
          ) : null}
        </span>
        <span className="text-xs text-slate-600">
          {formatLocalDateTime(batch.created_at)} ·{" "}
          {Object.entries(batch.outcome_counts)
            .map(([k, v]) => `${k}: ${v}`)
            .join(", ") || "no items"}
        </span>
      </button>
      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}
      {open ? (
        <div className="mt-3 space-y-3">
          {canExport && (hasRetryable || hasUncertain) ? (
            <div className="flex gap-2">
              {hasUncertain ? (
                <Button
                  variant="primary"
                  size="md"
                  className="text-xs"
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void act(() => reconcileQuizExport(courseId, quizId, batch.id))
                  }
                >
                  Reconcile uncertain
                </Button>
              ) : null}
              {hasRetryable ? (
                <Button
                  variant="emphasis"
                  size="md"
                  className="text-xs"
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void act(() => retryQuizExport(courseId, quizId, batch.id))
                  }
                >
                  Retry failed items
                </Button>
              ) : null}
            </div>
          ) : null}
          {detail ? (
            <>
            <div className="flex flex-wrap items-center gap-3">
              <label className="flex items-center gap-2 text-sm font-medium text-slate-700">
                <input type="checkbox" checked={onlyNeedsAction} onChange={(e) => setOnlyNeedsAction(e.target.checked)} />
                Show only items needing action
              </label>
              <p role="status" className="text-sm text-slate-600">
                Showing {visibleItems.length} of {detail.items.length} items; {actionCount} need action.
              </p>
            </div>
            {visibleItems.length === 0 ? (
              <p className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
                No failed, uncertain, or changed items in this export.
              </p>
            ) : (
            <ScrollRegion label={`Export batch ${batch.id} item details table`} className="overflow-x-auto rounded border border-slate-200">
              <table className="w-full text-left text-sm tabular-nums">
                <thead className="border-b border-slate-200 bg-slate-50">
                  <tr>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">Student</th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">Provider user</th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">Total</th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">Status</th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">Attempts</th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">Error</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleItems.map((item: QuizExportItem) => (
                    <tr key={item.id} className="border-t border-slate-100">
                      <th scope="row" className="px-3 py-2 text-left font-normal">
                        {item.enrollment_id ? (
                          <InlineRouterLink to={`/courses/${courseId}/quizzes/${quizId}/grading?enrollment=${item.enrollment_id}`}>
                            {item.student_name}
                          </InlineRouterLink>
                        ) : item.student_name}
                      </th>
                      <td className="px-3 py-2">{item.provider_user_id}</td>
                      <td className="px-3 py-2">{formatPoints(item.intended_total)}</td>
                      <td className="px-3 py-2">
                        <ExportItemStatusBadge status={item.status} />
                        {item.needs_reexport ? (
                          <>
                            <span
                              className="ml-1 rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800"
                              title="Grade changed after this item was accepted"
                            >
                              stale
                            </span>
                            <div className="mt-0.5 text-xs text-amber-800">
                              Grade changed after acceptance.
                            </div>
                          </>
                        ) : null}
                      </td>
                      <td className="px-3 py-2">{item.attempts}</td>
                      <td className="max-w-48 break-words px-3 py-2 text-red-700">
                        {item.error ?? ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollRegion>
            )}
            </>
          ) : (
            <LoadingState label="Loading batch items…" />
          )}
        </div>
      ) : null}
    </li>
  );
}

/**
 * Staff LMS export panel for a quiz (P29-01/P29-02).
 *
 * Export writes each released, fully-graded learner total to the linked
 * LMS assignment. Staff permitted by the course grade-export policy
 * trigger batches, reconcile uncertain outcomes via provider read-back,
 * and retry definite failures; other staff can inspect batches and
 * download the responses CSV.
 */
function LinkedQuizExportsPanel({
  courseId,
  quiz,
  canExport,
  readiness = null,
}: {
  courseId: string;
  quiz: Quiz;
  canExport: boolean;
  readiness?: QuizReviewReadiness | null;
}) {
  const [batches, setBatches] = useState<QuizExportBatch[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setBatches(await listQuizExports(courseId, quiz.id));
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load exports."));
    }
  }, [courseId, quiz.id]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const hasActive = (batches ?? []).some(
    (b) => b.status === "pending" || b.status === "running",
  );
  useEffect(() => {
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      void listQuizExports(courseId, quiz.id)
        .then(setBatches)
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [hasActive, courseId, quiz.id]);

  async function onExport() {
    setBusy(true);
    setError(null);
    try {
      await startQuizExport(courseId, quiz.id);
      await load();
    } catch (e) {
      setError(errorDetail(e, "Export could not be started."));
    } finally {
      setBusy(false);
    }
  }

  const exportState = quiz.export;
  const canStartExport =
    canExport && exportState.released && exportState.destination !== null;
  const exportDisabledReason = !exportState.destination
    ? "Link this quiz to an LMS gradebook item before exporting."
    : !exportState.released
      ? "Release grades to learners before exporting to the LMS."
      : undefined;

  return (
    <section
      aria-labelledby="quiz-exports-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="quiz-exports-heading" className="text-lg font-semibold">
            LMS export
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            {exportState.destination
              ? `Writes released totals to ${exportState.destination.name} (${exportState.destination.provider}).`
              : "LMS export requires a linked gradebook item — link this assignment via LTI first."}
            {" "}
            <InlineLink
              href={quizResponsesCsvUrl(courseId, quiz.id)}
              download
            >
              Download responses CSV
            </InlineLink>
          </p>
        </div>
        {canExport ? (
          <ConfirmAction
            actionLabel="Export grades to LMS"
            confirmLabel="Yes, export grades"
            busyLabel="Starting export…"
            description={
              <div className="space-y-2">
                <p>
                  Export released quiz grades to the linked LMS assignment?
                  Quizzes do not use a separate approval snapshot; this export
                  writes the current released results revision.
                </p>
                {readiness ? (
                  <ul className="list-disc space-y-1 pl-5">
                    <li>
                      Complete submitted totals in export scope:{" "}
                      {readiness.fully_graded_submitted_attempts}.
                    </li>
                    <li>
                      Incomplete submitted attempts: {readiness.incomplete_submitted_attempts};
                      any incomplete submitted attempt blocks export until manual grading is finished.
                    </li>
                    <li>
                      In-progress attempts omitted rather than zero-filled:{" "}
                      {readiness.in_progress_attempts}.
                    </li>
                    <li>
                      Active roster learners with no attempt omitted rather than zero-filled:{" "}
                      {readiness.no_attempts}.
                    </li>
                    <li>
                      Otherwise complete totals whose roster identity is not linked to this
                      course's provider: {readiness.provider_ineligible_exportable_totals}.
                    </li>
                  </ul>
                ) : null}
              </div>
            }
            disabled={!canStartExport}
            disabledReason={exportDisabledReason}
            busy={busy}
            onConfirm={() => void onExport()}
          />
        ) : null}
      </div>
      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}
      {batches === null ? (
        <LoadingState label="Loading exports…" />
      ) : batches.length === 0 ? (
        <p className="mt-3 text-sm text-slate-600">No export batches yet.</p>
      ) : (
        <ul className="mt-4 rounded-lg border border-slate-200">
          {batches.map((batch) => (
            <ExportBatchRow
              key={batch.id}
              courseId={courseId}
              quizId={quiz.id}
              batch={batch}
              canExport={canExport}
              onChanged={() => void load()}
            />
          ))}
        </ul>
      )}
    </section>
  );
}


function QuizResponsesCsvSection({
  courseId,
  quizId,
}: {
  courseId: string;
  quizId: number;
}) {
  return (
    <section
      aria-labelledby="quiz-csv-export-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <h2 id="quiz-csv-export-heading" className="text-lg font-semibold">
        CSV export
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Download per-attempt responses and scores as a CSV file.{" "}
        <InlineLink href={quizResponsesCsvUrl(courseId, quizId)} download>
          Download responses CSV
        </InlineLink>
      </p>
    </section>
  );
}

/** Quiz export affordances appropriate to the course's linkage state. */
export function QuizExportsPanel({
  courseId,
  quiz,
  canExport,
  courseLmsLinked = true,
  readiness = null,
}: {
  courseId: string;
  quiz: Quiz;
  canExport: boolean;
  courseLmsLinked?: boolean;
  readiness?: QuizReviewReadiness | null;
}) {
  if (!courseLmsLinked) {
    return <QuizResponsesCsvSection courseId={courseId} quizId={quiz.id} />;
  }
  return (
    <LinkedQuizExportsPanel
      courseId={courseId}
      quiz={quiz}
      canExport={canExport}
      readiness={readiness}
    />
  );
}
