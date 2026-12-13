import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE =
  'button, [href], input, select, textarea, summary, [tabindex]:not([tabindex="-1"])';

/**
 * Shared modal-dialog focus management (WCAG 2.1.2/2.4.3/4.1.2).
 *
 * While `open` is true this hook:
 * - moves focus into the dialog — to `initialFocus` when given, else the
 *   first focusable element, else the dialog container itself (give the
 *   container `tabIndex={-1}` so this fallback can land);
 * - traps Tab/Shift+Tab within the dialog;
 * - invokes `onEscape` when Escape is pressed (the dialog decides whether
 *   that means close — dirty-form confirmation flows may ignore it);
 * - restores focus to the element that had focus when the dialog opened.
 *
 * The dialog element must carry `role="dialog"` and `aria-modal="true"`;
 * aria-modal is what keeps the background out of the accessibility tree
 * for assistive technology while the visual trap handles keyboards.
 *
 * Focus restoration is keyed on the open→closed transition: if the opener
 * was unmounted while the dialog was open (e.g. navigation), focus falls
 * back to <body> rather than being lost entirely.
 *
 * Known limitation: simultaneous dialogs are not coordinated — if two are
 * open at once, Escape reaches both and the Tab traps race. Current UI
 * flows avoid stacking (workspace shortcuts are suppressed while any
 * dialog is open); if a stacking flow is ever introduced, gate handlers
 * on a module-level topmost-dialog stack here.
 */
export function useDialogFocus(
  open: boolean,
  dialogRef: RefObject<HTMLElement | null>,
  options?: {
    onEscape?: () => void;
    initialFocus?: RefObject<HTMLElement | null>;
  },
) {
  // Latest options without re-running the effect (which would steal and
  // restore focus again) when inline callbacks change identity.
  const optionsRef = useRef(options);
  useEffect(() => {
    optionsRef.current = options;
  });

  useEffect(() => {
    if (!open) return;
    const opener =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    const dialog = dialogRef.current;

    const focusables = () =>
      dialog
        ? Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
            (el) => !el.hasAttribute("disabled"),
          )
        : [];

    const target =
      optionsRef.current?.initialFocus?.current ?? focusables()[0] ?? dialog;
    target?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        optionsRef.current?.onEscape?.();
        return;
      }
      if (e.key !== "Tab" || !dialog) return;
      const items = focusables();
      if (items.length === 0) {
        // Nothing focusable inside: keep focus on the container.
        e.preventDefault();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey) {
        if (active === first || !dialog.contains(active)) {
          e.preventDefault();
          last.focus();
        }
      } else if (active === last || !dialog.contains(active)) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (opener && opener.isConnected) {
        opener.focus();
      }
    };
  }, [open, dialogRef]);
}
