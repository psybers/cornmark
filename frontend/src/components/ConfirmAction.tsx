import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";

/**
 * Two-step inline confirmation for consequential staff actions such as
 * learner grade release and LMS export. The first click explains the
 * consequence in place; the second click performs the action.
 */
type ConfirmActionProps = {
  actionLabel: string;
  confirmLabel: string;
  busyLabel?: string;
  description: ReactNode;
  disabled?: boolean;
  disabledReason?: string;
  busy?: boolean;
  error?: string | null;
  tone?: "primary" | "warning";
  onConfirm: () => void;
};

export function ConfirmAction(props: ConfirmActionProps) {
  return (
    <ConfirmActionInner
      key={props.disabled ? "disabled" : "enabled"}
      {...props}
    />
  );
}

function ConfirmActionInner({
  actionLabel,
  confirmLabel,
  busyLabel,
  description,
  disabled = false,
  disabledReason,
  busy = false,
  error = null,
  tone = "primary",
  onConfirm,
}: ConfirmActionProps) {
  const [confirming, setConfirming] = useState(false);
  const panelId = useId();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const confirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreFocusRef = useRef(false);

  const closeConfirmation = useCallback(() => {
    restoreFocusRef.current = true;
    setConfirming(false);
  }, []);

  useEffect(() => {
    if (confirming) {
      confirmRef.current?.focus();
    } else if (restoreFocusRef.current) {
      restoreFocusRef.current = false;
      triggerRef.current?.focus();
    }
  }, [confirming]);

  const palette =
    tone === "warning"
      ? {
          button: "border-amber-600 bg-amber-600 hover:bg-amber-700 focus-visible:outline-amber-600",
          panel: "border-amber-300 bg-amber-50",
        }
      : {
          button: "border-sky-700 bg-sky-700 hover:bg-sky-800 focus-visible:outline-sky-700",
          panel: "border-amber-300 bg-amber-50",
        };

  return (
    <div className="space-y-2">
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled || busy}
        aria-expanded={confirming}
        aria-controls={panelId}
        onClick={() => {
          if (confirming) {
            closeConfirmation();
          } else {
            setConfirming(true);
          }
        }}
        className={`rounded border px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50 focus-visible:outline focus-visible:outline-2 ${palette.button}`}
      >
        {busy ? (busyLabel ?? "Working…") : actionLabel}
      </button>
      {disabled && disabledReason ? (
        <p className="text-xs text-slate-500">{disabledReason}</p>
      ) : null}
      {confirming && !disabled ? (
        <div
          id={panelId}
          role="group"
          aria-label={`${actionLabel} confirmation`}
          className={`max-w-xl rounded border p-3 text-sm text-slate-800 ${palette.panel}`}
          onKeyDown={(event) => {
            if (event.key === "Escape" && !busy) closeConfirmation();
          }}
        >
          <div className="text-sm">{description}</div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              ref={confirmRef}
              type="button"
              disabled={busy}
              onClick={() => {
                closeConfirmation();
                onConfirm();
              }}
              className={`rounded border px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50 focus-visible:outline focus-visible:outline-2 ${palette.button}`}
            >
              {busy ? (busyLabel ?? "Working…") : confirmLabel}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={closeConfirmation}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-700"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
    </div>
  );
}
