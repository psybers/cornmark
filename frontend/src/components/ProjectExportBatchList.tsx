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
import { ExportItemStatusBadge } from "./StatusBadge";
import { InlineError, LoadingState } from "./states";
import { formatLocalDateTime } from "../lib/timezone";
import { Button } from "./Button";
import { formatPoints } from "../lib/points";
import { ScrollRegion } from "./ScrollRegion";
import { exportItemNeedsAction, filterExportItems } from "../lib/exportTriage";
import { InlineRouterLink } from "./InlineLink";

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
  projectId,
  batch,
  canExport,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  batch: ProjectExportBatch;
  canExport: boolean;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<ProjectExportBatchDetail | null>(null);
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
          Batch #{batch.id} — results revision {batch.results_revision}, version{" "}
          {batch.version}
          {batch.reexport ? (
            <span className="ml-2 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
              Re-export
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
                    void act(() => reconcileProjectExport(courseId, projectId, batch.id))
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
                    void act(() => retryProjectExport(courseId, projectId, batch.id))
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
                  {visibleItems.map((item: ProjectExportItem) => (
                    <tr key={item.id} className="border-t border-slate-100">
                      <th scope="row" className="px-3 py-2 text-left font-normal">
                        {item.attempt_id ? (
                          <InlineRouterLink to={`/courses/${courseId}/code-projects/${projectId}/submissions/${item.attempt_id}`}>
                            {item.student_name}
                          </InlineRouterLink>
                        ) : item.student_name}
                      </th>
                      <td className="px-3 py-2">{item.provider_user_id}</td>
                      <td className="px-3 py-2">{formatPoints(item.intended_total)}</td>
                      <td className="px-3 py-2">
                        <ExportItemStatusBadge status={item.status} />
                        {item.needs_reexport ? (
                          <span className="ml-1 rounded border border-amber-300 bg-amber-50 px-1 py-0.5 text-[10px] text-amber-800">
                            changed
                          </span>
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


export function ProjectExportBatchList({
  courseId,
  projectId,
  batches,
  canExport,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  batches: ProjectExportBatch[];
  canExport: boolean;
  onChanged: () => void;
}) {
  if (batches.length === 0) {
    return (
      <p className="mt-3 text-sm text-slate-600">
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
          canExport={canExport}
          onChanged={onChanged}
        />
      ))}
    </ul>
  );
}
