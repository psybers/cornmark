import { useRef, type ReactNode } from "react";
import { twMerge } from "tailwind-merge";

import { useDialogFocus } from "../lib/useDialogFocus";

/**
 * Shared centered-card modal primitive. Focus management (initial focus,
 * Tab trapping, Escape, opener restoration) is provided by the shared
 * `useDialogFocus` hook so every modal in the app behaves identically;
 * backdrop presses invoke the same close path as Escape. Dialogs with
 * non-card overlay layouts (full-screen viewers, lightboxes) use the
 * hook directly.
 */
export function ModalDialog({
  ariaLabel,
  ariaLabelledBy,
  children,
  className = "",
  onClose,
}: {
  ariaLabel?: string;
  ariaLabelledBy?: string;
  children: ReactNode;
  className?: string;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useDialogFocus(true, dialogRef, { onEscape: onClose });

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        className={twMerge(
          "max-h-[90vh] max-w-full overflow-y-auto rounded-lg bg-white p-6 shadow-xl",
          className,
        )}
      >
        {children}
      </div>
    </div>
  );
}
