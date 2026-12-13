import type { ReactNode } from "react";
import { Button } from "./Button";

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

type InlineTone = "error" | "warning";

const INLINE_TONE_CLASS: Record<InlineTone, string> = {
  error: "text-red-700",
  warning: "text-amber-800",
};

const INLINE_PANEL_TONE_CLASS: Record<InlineTone, string> = {
  error: "border-red-200 bg-red-50 text-red-800",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
};

interface InlineAlertProps {
  children: ReactNode;
  tone: InlineTone;
  size?: "xs" | "sm";
  panel?: boolean;
  className?: string;
}

export function InlineAlert({
  children,
  tone,
  size = "sm",
  panel = false,
  className = "",
}: InlineAlertProps) {
  const sizing = size === "xs" ? "text-xs" : "text-sm";
  const colors = panel ? INLINE_PANEL_TONE_CLASS[tone] : INLINE_TONE_CLASS[tone];
  const box = panel ? "rounded border px-3 py-2" : "";
  const classes = [box, sizing, colors, className].filter(Boolean).join(" ");
  return (
    <p role="alert" className={classes}>
      {children}
    </p>
  );
}

export function InlineError(props: Omit<InlineAlertProps, "tone">) {
  return <InlineAlert {...props} tone="error" />;
}

export function InlineWarning(props: Omit<InlineAlertProps, "tone">) {
  return <InlineAlert {...props} tone="warning" />;
}

interface InlineLoadingProps {
  label?: string;
  className?: string;
  /** Compact sizing without stacking conflicting Tailwind text-size utilities. */
  size?: "xs" | "sm";
  /** Use a paragraph for standalone loading copy; keep the default span inside
   * paragraphs, list items, and other phrasing-content contexts. */
  as?: "span" | "p";
}

/** Inline loading is initial or disclosure content, so it stays visual-only.
 * Use StatusText for a deliberate user-triggered asynchronous transition. */
export function InlineLoading({
  label = "Loading…",
  className = "",
  size = "sm",
  as: Component = "span",
}: InlineLoadingProps) {
  const sizing = size === "xs" ? "text-xs" : "text-sm";
  return (
    <Component
      className={[sizing, "text-slate-600", className].filter(Boolean).join(" ")}
    >
      {label}
    </Component>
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
        <Button
          variant="danger"
          size="lg"
          className="mt-4"
          type="button"
          onClick={onRetry}
        >
          Try again
        </Button>
      ) : null}
    </StatePanel>
  );
}
