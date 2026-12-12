import { useCallback, useEffect, useRef, useState } from "react";
import type { MouseEvent, ReactNode } from "react";

import { ApiError } from "../api/client";

/** API/client validation messages keyed by the API field name. */
export type FieldErrorMap = Record<string, string[]>;

/** Describes the rendered control associated with an API field name. */
export interface FieldErrorTarget {
  id: string;
  label: string;
}

export type FieldErrorTargets = Record<string, FieldErrorTarget>;

function unknownFieldMessage(field: string, messages: string[]): string {
  return `${field}: ${messages.join(" ")}`;
}

/**
 * Split API field errors into errors for controls rendered by the current
 * form and errors that must remain form-level because no editable control
 * for them is present.
 */
export function partitionFieldErrors(
  apiFieldErrors: FieldErrorMap,
  targets: FieldErrorTargets,
): { known: FieldErrorMap; unknown: string[] } {
  const known: FieldErrorMap = {};
  const unknown: string[] = [];
  for (const [field, messages] of Object.entries(apiFieldErrors)) {
    if (targets[field]) {
      known[field] = messages;
    } else {
      unknown.push(unknownFieldMessage(field, messages));
    }
  }
  return { known, unknown };
}

/**
 * Shared form-error state for API validation. Known field errors are exposed
 * for per-field rendering; non-field errors and errors for controls not in
 * the current form remain in formError.
 */
export function useFormErrors(fallback = "Something went wrong.") {
  const [fieldErrors, setFieldErrors] = useState<FieldErrorMap>({});
  const [formError, setFormError] = useState<string | null>(null);

  const clearErrors = useCallback(() => {
    setFieldErrors({});
    setFormError(null);
  }, []);

  const clearFieldError = useCallback((field: string) => {
    setFieldErrors((previous) => {
      if (!previous[field]?.length) return previous;
      const next = { ...previous };
      delete next[field];
      return next;
    });
  }, []);

  const setLocalFieldError = useCallback((field: string, message: string) => {
    setFormError(null);
    setFieldErrors({ [field]: [message] });
  }, []);

  const applyApiError = useCallback(
    (err: unknown, targets: FieldErrorTargets, message = fallback) => {
      setFieldErrors({});
      if (err instanceof ApiError) {
        const apiFieldErrors = (err.fieldErrors ?? {}) as FieldErrorMap;
        const { known, unknown } = partitionFieldErrors(apiFieldErrors, targets);
        setFieldErrors(known);
        if (unknown.length > 0) {
          setFormError(`${err.message} (${unknown.join("; ")})`);
        } else if (Object.keys(known).length === 0) {
          setFormError(err.message || message);
        } else {
          setFormError(null);
        }
        return;
      }
      setFormError(err instanceof Error ? err.message : message);
    },
    [fallback],
  );

  return {
    fieldErrors,
    formError,
    setFieldErrors,
    setFormError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  };
}

/**
 * ARIA props for a control with validation errors. Helper/description IDs
 * can be passed as describedBy and are preserved alongside the error ID.
 */
export function fieldErrorProps(
  id: string,
  messages: string[] | undefined,
  describedBy?: string,
) {
  const descriptionIds = [describedBy, messages?.length ? `${id}-error` : null]
    .filter(Boolean)
    .join(" ");
  return {
    ...(messages?.length ? { "aria-invalid": true as const } : {}),
    ...(descriptionIds ? { "aria-describedby": descriptionIds } : {}),
  };
}

/** Render validation messages adjacent to their control. */
export function FieldErrors({
  id,
  messages,
  className = "mt-1 space-y-0.5 text-sm text-red-700",
}: {
  id: string;
  messages?: string[];
  className?: string;
}) {
  if (!messages?.length) return null;
  return (
    <ul id={`${id}-error`} role="alert" className={className}>
      {messages.map((message, index) => (
        <li key={`${index}:${message}`}>{message}</li>
      ))}
    </ul>
  );
}

function focusField(id: string) {
  const control = document.getElementById(id);
  if (
    control instanceof HTMLElement &&
    typeof control.focus === "function"
  ) {
    control.focus({ preventScroll: true });
    if (typeof control.scrollIntoView === "function") {
      control.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }
}

/**
 * Visible validation summary with links that move focus to invalid fields.
 * The summary itself receives focus when it appears, satisfying the form
 * error-focus requirement without depending on field ordering in the DOM.
 */
export function FieldErrorSummary({
  errors,
  targets,
  title = "There is a problem with this form",
  className = "rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900",
  autoFocus = true,
}: {
  errors: FieldErrorMap;
  targets: FieldErrorTargets;
  title?: ReactNode;
  className?: string;
  /** Set false for autosaving forms where focus must remain in the editor. */
  autoFocus?: boolean;
}) {
  const summaryRef = useRef<HTMLDivElement | null>(null);
  const entries = Object.entries(errors).filter(
    ([field, messages]) => targets[field] && messages.length > 0,
  );
  const signature = entries
    .map(([field, messages]) => `${field}:${messages.join("\n")}`)
    .join("|");

  // Focus the summary only when it first appears (empty → non-empty).
  // Refocusing on every signature change would steal focus back from a
  // user who is mid-correction in a field while other errors remain.
  const wasEmptyRef = useRef(true);
  useEffect(() => {
    const isEmpty = !signature;
    if (autoFocus && !isEmpty && wasEmptyRef.current) {
      summaryRef.current?.focus();
    }
    wasEmptyRef.current = isEmpty;
  }, [autoFocus, signature]);

  if (entries.length === 0) return null;

  function onErrorLinkClick(event: MouseEvent<HTMLAnchorElement>, id: string) {
    event.preventDefault();
    focusField(id);
  }

  return (
    <div ref={summaryRef} tabIndex={-1} className={`${className} focus:outline-none`}>
      <p className="font-medium">{title}</p>
      <ul className="mt-1 list-inside list-disc space-y-0.5">
        {entries.map(([field]) => {
          const target = targets[field];
          return (
            <li key={field}>
              <a
                href={`#${target.id}`}
                onClick={(event) => onErrorLinkClick(event, target.id)}
                className="font-medium text-red-900 underline underline-offset-2"
              >
                {target.label}
              </a>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Render the non-field portion of a form validation failure. */
export function FormError({
  message,
  className = "rounded bg-red-50 px-3 py-2 text-sm text-red-800",
}: {
  message: string | null;
  className?: string;
}) {
  if (!message) return null;
  return (
    <p role="alert" className={className}>
      {message}
    </p>
  );
}
