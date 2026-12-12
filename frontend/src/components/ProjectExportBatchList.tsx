import { useEffect, useState } from "react";

import {
  ApiError,
  getProjectExport,
  reconcileProjectExport,
  retryProjectExport,
  type ProjectExportBatch,
  type ProjectExportBatchDetail,
  type ProjectExportItem,
} from "../api/client";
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
  projectId,
  batch,
  isInstructor,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  batch: ProjectExportBatch;
  isInstructor: boolean;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<ProjectExportBatchDetail | null>(null);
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
      setDetail(await getProjectExport(courseId, projectId, batch.id));
    } catch (e) {
      setError(errorDetail(e, "Failed to load export batch."));
    }
  }

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      setDetail(await getProjectExport(courseId, projectId, batch.id));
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
      void getProjectExport(courseId, projectId, batch.id)
        .then(setDetail)
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [detailInFlight, courseId, projectId, batch.id]);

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
          Batch #{batch.id} — results revision {batch.results_revision}, version{" "}
          {batch.version}
          {batch.reexport ? (
            <span className="ml-2 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
              Re-export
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
                    void act(() => reconcileProjectExport(courseId, projectId, batch.id))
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
                    void act(() => retryProjectExport(courseId, projectId, batch.id))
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
                  {detail.items.map((item: ProjectExportItem) => (
                    <tr key={item.id} className="border-t border-slate-100">
                      <th scope="row" className="px-3 py-2 text-left font-normal">{item.student_name}</th>
                      <td className="px-3 py-2">{item.provider_user_id}</td>
                      <td className="px-3 py-2">{item.intended_total}</td>
                      <td className="px-3 py-2">
                        <ExportStatusBadge status={item.status} />
                        {item.needs_reexport ? (
                          <span className="ml-1 rounded border border-amber-300 bg-amber-50 px-1 py-0.5 text-[10px] text-amber-800">
                            changed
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


export function ProjectExportBatchList({
  courseId,
  projectId,
  batches,
  isInstructor,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  batches: ProjectExportBatch[];
  isInstructor: boolean;
  onChanged: () => void;
}) {
  if (batches.length === 0) {
    return (
      <p className="mt-3 text-sm text-slate-500">
        No exports yet. Exports require current instructor approval and send
        approved totals to the linked LMS assignment.
      </p>
    );
  }
  return (
    <ul className="mt-3">
      {batches.map((batch) => (
        <ExportBatchRow
          key={batch.id}
          courseId={courseId}
          projectId={projectId}
          batch={batch}
          isInstructor={isInstructor}
          onChanged={onChanged}
        />
      ))}
    </ul>
  );
}
