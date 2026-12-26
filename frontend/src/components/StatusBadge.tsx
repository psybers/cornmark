import type { ReactNode } from "react";

export type StatusTone =
  | "neutral"
  | "info"
  | "success"
  | "warning"
  | "danger"
  | "violet"
  | "teal";

const TONE_CLASS: Record<StatusTone, string> = {
  neutral: "border-slate-300 bg-slate-100 text-slate-600",
  info: "border-sky-300 bg-sky-50 text-sky-800",
  success: "border-emerald-300 bg-emerald-50 text-emerald-800",
  warning: "border-amber-300 bg-amber-50 text-amber-800",
  danger: "border-red-300 bg-red-50 text-red-800",
  violet: "border-violet-300 bg-violet-50 text-violet-800",
  teal: "border-teal-300 bg-teal-50 text-teal-800",
};

const BADGE_CLASS: Record<string, string> = {
  draft: TONE_CLASS.neutral,
  unpublished: "border-slate-300 bg-slate-50 text-slate-600",
  published: TONE_CLASS.warning,
  open: "border-teal-300 bg-teal-50 text-teal-800",
  closed: "border-slate-300 bg-slate-50 text-slate-600",
};

const FALLBACK_CLASS = TONE_CLASS.neutral;

export function StatusBadge({
  state,
  tone,
  className = "",
  children,
}: {
  state: string;
  tone?: StatusTone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-block whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium ${
        tone ? TONE_CLASS[tone] : (BADGE_CLASS[state] ?? FALLBACK_CLASS)
      } ${className}`}
    >
      {children}
    </span>
  );
}

const EXPORT_ITEM_TONE: Record<string, StatusTone> = {
  sent: "success",
  accepted: "success",
  uncertain: "warning",
  failed: "danger",
  not_sent: "danger",
};

export function ExportItemStatusBadge({ status }: { status: string }) {
  return (
    <StatusBadge state={status} tone={EXPORT_ITEM_TONE[status] ?? "neutral"}>
      {status.replaceAll("_", " ")}
    </StatusBadge>
  );
}

const EXPORT_BATCH_LABEL: Record<string, string> = {
  pending: "Queued",
  running: "Running",
  succeeded: "Succeeded",
  partial: "Partially exported",
  failed: "Failed",
  cancelled: "Cancelled",
};

const EXPORT_BATCH_TONE: Record<string, StatusTone> = {
  pending: "info",
  running: "info",
  succeeded: "success",
  partial: "warning",
  failed: "danger",
  cancelled: "danger",
};

export function ExportBatchStatusBadge({ status }: { status: string }) {
  return (
    <StatusBadge state={status} tone={EXPORT_BATCH_TONE[status] ?? "info"}>
      {EXPORT_BATCH_LABEL[status] ?? status}
    </StatusBadge>
  );
}

const ATTEMPT_STATE_TONE: Record<string, StatusTone> = {
  pending: "warning",
  completed: "success",
  failed: "danger",
  cancelled: "neutral",
};

export function AttemptStateBadge({
  state,
  children,
}: {
  state: string;
  children?: ReactNode;
}) {
  return (
    <StatusBadge state={state} tone={ATTEMPT_STATE_TONE[state] ?? "neutral"}>
      {children ?? state}
    </StatusBadge>
  );
}

const REGRADE_STATUS_LABEL: Record<string, string> = {
  pending: "Pending",
  upheld: "Upheld",
  adjusted: "Adjusted",
  denied: "Denied",
};

const REGRADE_STATUS_TONE: Record<string, StatusTone> = {
  pending: "warning",
  upheld: "success",
  adjusted: "success",
  denied: "neutral",
};

export function regradeStatusLabel(status: string): string {
  return REGRADE_STATUS_LABEL[status] ?? status;
}

export function RegradeStatusBadge({ status }: { status: string }) {
  return (
    <StatusBadge state={status} tone={REGRADE_STATUS_TONE[status] ?? "neutral"}>
      {regradeStatusLabel(status)}
    </StatusBadge>
  );
}
