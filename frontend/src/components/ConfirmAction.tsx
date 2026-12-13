import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";

import { InlineError } from "./states";
import { Button } from "./Button";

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

  return (
    <div className="space-y-2">
      <Button
        ref={triggerRef}
        variant={tone === "warning" ? "warning" : "primary"}
        size="md"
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
      >
        {busy ? (busyLabel ?? "Working…") : actionLabel}
      </Button>
      {disabled && disabledReason ? (
        <p className="text-xs text-slate-600">{disabledReason}</p>
      ) : null}
      {confirming && !disabled ? (
        <div
          id={panelId}
          role="group"
          aria-label={`${actionLabel} confirmation`}
          className="max-w-xl rounded border border-amber-300 bg-amber-50 p-3 text-sm text-slate-800"
          onKeyDown={(event) => {
            if (event.key === "Escape" && !busy) closeConfirmation();
          }}
        >
          <div className="text-sm">{description}</div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              ref={confirmRef}
              variant={tone === "warning" ? "warning" : "primary"}
              size="md"
              disabled={busy}
              onClick={() => {
                closeConfirmation();
                onConfirm();
              }}
            >
              {busy ? (busyLabel ?? "Working…") : confirmLabel}
            </Button>
            <Button
              variant="secondary"
              size="md"
              type="button"
              disabled={busy}
              onClick={closeConfirmation}
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}
    </div>
  );
}
