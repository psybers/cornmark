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
} from "../api/client";
import { ConfirmAction } from "./ConfirmAction";
import { LoadingState } from "./states";
import { formatLocalDateTime } from "../lib/timezone";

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

function ExportStatusBadge({ status }: { status: string }) {
  const className =
    status === "sent" || status === "accepted"
      ? "bg-emerald-100 text-emerald-800"
      : status === "uncertain"
        ? "bg-amber-100 text-amber-800"
        : status === "failed" || status === "not_sent"
          ? "bg-red-100 text-red-800"
          : "bg-slate-200 text-slate-700";
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${className}`}>
      {status.replaceAll("_", " ")}
    </span>
  );
}

function ExportBatchRow({
  courseId,
  quizId,
  batch,
  isInstructor,
  onChanged,
}: {
  courseId: string;
  quizId: number;
  batch: QuizExportBatch;
  isInstructor: boolean;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<QuizExportBatchDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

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
        <span className="text-xs text-slate-500">
          {formatLocalDateTime(batch.created_at)} ·{" "}
          {Object.entries(batch.outcome_counts)
            .map(([k, v]) => `${k}: ${v}`)
            .join(", ") || "no items"}
        </span>
      </button>
      {error ? (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {open ? (
        <div className="mt-3 space-y-3">
          {isInstructor && (hasRetryable || hasUncertain) ? (
            <div className="flex gap-2">
              {hasUncertain ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void act(() => reconcileQuizExport(courseId, quizId, batch.id))
                  }
                  className="rounded bg-sky-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                >
                  Reconcile uncertain
                </button>
              ) : null}
              {hasRetryable ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void act(() => retryQuizExport(courseId, quizId, batch.id))
                  }
                  className="rounded bg-slate-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  Retry failed items
                </button>
              ) : null}
            </div>
          ) : null}
          {detail ? (
            <div className="overflow-x-auto rounded border border-slate-200">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>
                    <th scope="col" className="px-3 py-2">Student</th>
                    <th scope="col" className="px-3 py-2">Provider user</th>
                    <th scope="col" className="px-3 py-2">Total</th>
                    <th scope="col" className="px-3 py-2">Status</th>
                    <th scope="col" className="px-3 py-2">Attempts</th>
                    <th scope="col" className="px-3 py-2">Error</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.items.map((item: QuizExportItem) => (
                    <tr key={item.id} className="border-t border-slate-100">
                      <th scope="row" className="px-3 py-2 text-left font-normal">{item.student_name}</th>
                      <td className="px-3 py-2">{item.provider_user_id}</td>
                      <td className="px-3 py-2">{item.intended_total}</td>
                      <td className="px-3 py-2">
                        <ExportStatusBadge status={item.status} />
                        {item.needs_reexport ? (
                          <span
                            className="ml-1 rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800"
                            title="Grade changed after this item was accepted"
                          >
                            stale
                          </span>
                        ) : null}
                      </td>
                      <td className="px-3 py-2">{item.attempts}</td>
                      <td className="max-w-48 truncate px-3 py-2 text-red-700">
                        {item.error ?? ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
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
 * LMS assignment. Instructors trigger batches, reconcile uncertain
 * outcomes via provider read-back, and retry definite failures; TAs can
 * inspect batches and download the responses CSV.
 */
export function QuizExportsPanel({
  courseId,
  quiz,
  isInstructor,
}: {
  courseId: string;
  quiz: Quiz;
  isInstructor: boolean;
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
  const canExport =
    isInstructor && exportState.released && exportState.destination !== null;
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
            <a
              href={quizResponsesCsvUrl(courseId, quiz.id)}
              className="text-sky-700 underline underline-offset-2"
              download
            >
              Download responses CSV
            </a>
          </p>
        </div>
        {isInstructor ? (
          <ConfirmAction
            actionLabel="Export grades to LMS"
            confirmLabel="Yes, export grades"
            busyLabel="Starting export…"
            description={
              <p>
                Export released quiz grades to the linked LMS assignment?
                Quizzes do not use a separate approval snapshot; this export
                writes the current released results revision.
              </p>
            }
            disabled={!canExport}
            disabledReason={exportDisabledReason}
            busy={busy}
            onConfirm={() => void onExport()}
          />
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {batches === null ? (
        <LoadingState label="Loading exports…" />
      ) : batches.length === 0 ? (
        <p className="mt-3 text-sm text-slate-500">No export batches yet.</p>
      ) : (
        <ul className="mt-4 rounded-lg border border-slate-200">
          {batches.map((batch) => (
            <ExportBatchRow
              key={batch.id}
              courseId={courseId}
              quizId={quiz.id}
              batch={batch}
              isInstructor={isInstructor}
              onChanged={() => void load()}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
