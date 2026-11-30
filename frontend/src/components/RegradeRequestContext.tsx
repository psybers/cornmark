import type { ReactNode } from "react";

export interface RegradeRequestContextData {
  id: number;
  status: string;
  reason: string;
  resolution_note: string;
  student_label: string;
  created_at: string;
  resolved_at: string | null;
}

const STATUS_LABEL: Record<string, string> = {
  pending: "Pending",
  upheld: "Upheld",
  adjusted: "Adjusted",
  denied: "Denied",
};

const STATUS_CLASS: Record<string, string> = {
  pending: "border-amber-300 bg-amber-50 text-amber-800",
  upheld: "border-emerald-300 bg-emerald-50 text-emerald-800",
  adjusted: "border-emerald-300 bg-emerald-50 text-emerald-800",
  denied: "border-slate-300 bg-slate-100 text-slate-600",
};

/** Staff-side request context shown inside a grading view. */
export function RegradeRequestContext({
  request,
  itemLabel,
  children,
}: {
  request: RegradeRequestContextData;
  itemLabel: string;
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
        <span
          className={`rounded-full border px-2 py-0.5 text-xs font-medium ${
            STATUS_CLASS[request.status] ??
            "border-slate-300 bg-slate-100 text-slate-600"
          }`}
        >
          {STATUS_LABEL[request.status] ?? request.status}
        </span>
        <span className="text-xs text-slate-500">
          {request.student_label} · {itemLabel} · filed{" "}
          {new Date(request.created_at).toLocaleString()}
        </span>
      </div>
      <div className="mt-3">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          Student dispute
        </p>
        <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800">
          {request.reason}
        </p>
      </div>
      {request.resolution_note ? (
        <p className="mt-2 text-sm text-slate-700">
          <span className="font-medium">Resolution note:</span>{" "}
          {request.resolution_note}
        </p>
      ) : null}
      {children}
    </section>
  );
}
