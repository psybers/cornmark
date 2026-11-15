import type { ReactNode } from "react";

interface StatePanelProps {
  children: ReactNode;
  className?: string;
}

function StatePanel({ children, className = "" }: StatePanelProps) {
  return (
    <div
      className={`rounded-lg border border-slate-200 bg-white p-6 text-center ${className}`}
    >
      {children}
    </div>
  );
}

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return (
    <StatePanel>
      <p role="status" className="text-slate-600">
        {label}
      </p>
    </StatePanel>
  );
}

interface EmptyStateProps {
  title: string;
  description?: string;
  action?: ReactNode;
}

export function EmptyState({ title, description, action }: EmptyStateProps) {
  return (
    <StatePanel>
      <h2 className="text-base font-semibold text-slate-800">{title}</h2>
      {description ? <p className="mt-1 text-sm text-slate-600">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </StatePanel>
  );
}

interface ErrorStateProps {
  title?: string;
  detail?: string;
  onRetry?: () => void;
}

export function ErrorState({
  title = "Something went wrong",
  detail,
  onRetry,
}: ErrorStateProps) {
  return (
    <StatePanel className="border-red-200 bg-red-50">
      <p role="alert" className="font-medium text-red-800">
        {title}
      </p>
      {detail ? <p className="mt-1 text-sm text-red-700">{detail}</p> : null}
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 rounded bg-red-700 px-4 py-2 text-sm font-medium text-white hover:bg-red-800"
        >
          Try again
        </button>
      ) : null}
    </StatePanel>
  );
}
