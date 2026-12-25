import type { ReactNode } from "react";

import { formatDateTimeInTimeZone } from "../lib/timezone";
import { RegradeStatusBadge } from "./StatusBadge";

export interface RegradeRequestContextData {
  id: number;
  status: string;
  reason: string;
  resolution_note: string;
  student_label: string;
  created_at: string;
  resolved_at: string | null;
}

/** Staff-side request context shown inside a grading view. */
export function RegradeRequestContext({
  request,
  itemLabel,
  timeZone = null,
  children,
}: {
  request: RegradeRequestContextData;
  itemLabel: string;
  timeZone?: string | null;
  children?: ReactNode;
}) {
  return (
    <section
      aria-label={`Regrade request ${request.id}`}
      className="rounded-lg border border-amber-200 bg-amber-50 p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold text-slate-900">
          Regrade request #{request.id}
        </h2>
        <RegradeStatusBadge status={request.status} />
        <span className="min-w-0 max-w-full text-xs break-words text-slate-600 [overflow-wrap:anywhere]">
          {request.student_label} · {itemLabel} · filed{" "}
          {formatDateTimeInTimeZone(request.created_at, timeZone)}
        </span>
      </div>
      <div className="mt-3">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
          Student dispute
        </p>
        <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800 [overflow-wrap:anywhere]">
          {request.reason}
        </p>
      </div>
      {request.resolution_note ? (
        <p className="mt-2 whitespace-pre-wrap text-sm text-slate-700 [overflow-wrap:anywhere]">
          <span className="font-medium">Resolution note:</span>{" "}
          {request.resolution_note}
        </p>
      ) : null}
      {children}
    </section>
  );
}
