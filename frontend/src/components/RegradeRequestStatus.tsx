/**
 * Learner-facing regrade-request history + dispute form (P19, ADR 0071).
 *
 * Shared by the exam grade view, the quiz grade view, and the
 * code-project results view: shows every request on the item
 * oldest-first — the learner's request text, status,
 * student-visible resolution note, and timestamps — and offers the
 * file/re-dispute action when the domain
 * allows it (no open request; any resolved request may be re-disputed).
 */

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type RefObject,
} from "react";

import { formatDateTimeInTimeZone } from "../lib/timezone";
import { RegradeStatusBadge } from "./StatusBadge";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { Button } from "./Button";

const REGRADE_STATUS_EXPLANATION: Record<string, string> = {
  pending:
    "Staff have received your request and have not decided it yet. This request has not changed the grade.",
  upheld: "Staff reviewed your request and kept the grade as it was.",
  adjusted:
    "Staff reviewed your request and recorded an adjusted grading decision.",
  denied: "Staff reviewed your request and did not approve the requested change.",
};

export function regradeStatusExplanation(status: string): string {
  return (
    REGRADE_STATUS_EXPLANATION[status] ??
    "Staff recorded an update for this request. Contact course staff if you need help understanding it."
  );
}

export interface RegradeRequestSummaryLike {
  id: number;
  reason: string;
  status: string;
  resolution_note: string;
  created_at: string;
  resolved_at: string | null;
  /** Decimal strings recorded on the resolving event; null/absent unless
   * the outcome was adjusted (``score_before`` is also null when staff
   * created the score from scratch rather than editing an existing one). */
  score_before?: string | null;
  score_after?: string | null;
}

/** Trim insignificant trailing zeros from a decimal string for display. */
function formatScoreValue(value: string): string {
  if (!value.includes(".")) return value;
  const trimmed = value.replace(/0+$/, "").replace(/\.$/, "");
  return trimmed === "" || trimmed === "-0" ? "0" : trimmed;
}

/** "point" for a single point (incl. -1), "points" otherwise — same
 * rule as lib/points.ts `pointsLabel`, but the full word. */
function pointWord(value: string): string {
  return Math.abs(Number(value)) === 1 ? "point" : "points";
}

/**
 * Plain-language before/after score line for an adjusted resolution, or
 * null when there is nothing meaningful to show (non-adjusted statuses,
 * or no scores recorded on the resolving event). Null sides render as
 * "no recorded score" — e.g. a create-from-scratch resolution has no
 * prior score, and a cleared score has no new one. Per-item maximum
 * points are not part of the request summary, so the line uses bare
 * point values; the surrounding grade view already labels the maximum.
 */
export function regradeScoreDeltaLine(
  summary: RegradeRequestSummaryLike,
): string | null {
  if (summary.status !== "adjusted") return null;
  const before = summary.score_before ?? null;
  const after = summary.score_after ?? null;
  if (before === null && after === null) return null;
  if (before !== null && after !== null) {
    if (before === after) {
      return `Score unchanged: ${formatScoreValue(before)} ${pointWord(before)}.`;
    }
    return `Score changed from ${formatScoreValue(before)} to ${formatScoreValue(after)} ${pointWord(after)}.`;
  }
  if (before === null && after !== null) {
    return `Score changed from no recorded score to ${formatScoreValue(after)} ${pointWord(after)}.`;
  }
  if (before !== null && after === null) {
    return `Score changed from ${formatScoreValue(before)} ${pointWord(before)} to no recorded score.`;
  }
  return null;
}

/**
 * Focus restoration for the regrade trigger ↔ dispute-form swap
 * (WCAG 2.4.3). The form autofocuses its textarea while open; when it
 * closes — cancel or successful submit — focus must not fall to the
 * document body. Parents wire `onClosed` into every path that dismisses
 * the form and pass `refs` to RegradeRequestStatus; the effect then
 * focuses the trigger when it is still offered, or the request-history
 * region otherwise (a fresh pending request suppresses the trigger).
 */
export interface RegradeFocusRefs {
  triggerRef: RefObject<HTMLButtonElement | null>;
  regionRef: RefObject<HTMLDivElement | null>;
}

export function useRegradeDisputeFocus(disputing: boolean): {
  refs: RegradeFocusRefs;
  onClosed: () => void;
} {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const regionRef = useRef<HTMLDivElement | null>(null);
  const restoreRef = useRef(false);
  useEffect(() => {
    if (!disputing && restoreRef.current) {
      restoreRef.current = false;
      (triggerRef.current ?? regionRef.current)?.focus();
    }
  }, [disputing]);
  const onClosed = useCallback(() => {
    restoreRef.current = true;
  }, []);
  return { refs: { triggerRef, regionRef }, onClosed };
}

export function hasRegradeRequestContent(
  summaries: RegradeRequestSummaryLike[] | null | undefined,
  canDispute: boolean,
): boolean {
  const history = summaries ?? [];
  const latest = history.length > 0 ? history[history.length - 1] : null;
  return (
    history.length > 0 ||
    (canDispute && (latest === null || latest.status !== "pending"))
  );
}

function RegradeRequestEntry({
  summary,
  timeZone,
}: {
  summary: RegradeRequestSummaryLike;
  timeZone: string | null;
}) {
  const deltaLine = regradeScoreDeltaLine(summary);
  return (
    <div className="space-y-1">
      <RegradeStatusBadge status={summary.status} />
      <p className="text-xs text-slate-600">
        {regradeStatusExplanation(summary.status)}
      </p>
      <p className="text-xs text-slate-600">
        <span className="font-medium">Your request:</span> {summary.reason}
      </p>
      {summary.resolution_note ? (
        <p className="text-xs text-slate-600">
          <span className="font-medium">Note from staff:</span>{" "}
          {summary.resolution_note}
        </p>
      ) : null}
      {deltaLine ? (
        <p className="text-xs text-slate-600">
          <span className="font-medium">Outcome:</span> {deltaLine}
        </p>
      ) : null}
      <p className="text-xs text-slate-600">
        Requested {formatDateTimeInTimeZone(summary.created_at, timeZone)}
        {summary.resolved_at
          ? ` · resolved ${formatDateTimeInTimeZone(summary.resolved_at, timeZone)}`
          : ""}
      </p>
    </div>
  );
}

export function RegradeRequestStatus({
  summaries,
  canDispute,
  onDispute,
  timeZone = null,
  focusRefs,
  currentScore,
}: {
  /** Full request history for the item, oldest first. */
  summaries: RegradeRequestSummaryLike[] | null | undefined;
  canDispute: boolean;
  onDispute: () => void;
  /** Course timezone used for learner-visible request timestamps. */
  timeZone?: string | null;
  /** Focus targets for the trigger ↔ dispute-form swap; see
   * useRegradeDisputeFocus. */
  focusRefs?: RegradeFocusRefs;
  /** Current persisted score for this item, if the released view has one. */
  currentScore?: string | null;
}) {
  const history = summaries ?? [];
  const latest = history.length > 0 ? history[history.length - 1] : null;
  const mayDispute = canDispute && (latest === null || latest.status !== "pending");
  if (!hasRegradeRequestContent(history, canDispute)) return null;
  return (
    <div
      ref={focusRefs?.regionRef}
      tabIndex={focusRefs ? -1 : undefined}
      className="mt-2 space-y-1.5"
    >
      {history.length > 0 ? (
        <div className="space-y-2">
          {history.length > 1 ? (
            <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
              Regrade history
            </p>
          ) : null}
          {history.map((summary) => (
            <RegradeRequestEntry key={summary.id} summary={summary} timeZone={timeZone} />
          ))}
          {currentScore ? (
            <p className="text-xs font-medium text-slate-700">
              Current score for this item: {currentScore}
            </p>
          ) : null}
        </div>
      ) : null}
      {mayDispute ? (
        <Button variant="text" size="xs"
          ref={focusRefs?.triggerRef}
          type="button"
          onClick={onDispute}
        >
          {latest === null ? "Request a regrade" : "Request another regrade"}
        </Button>
      ) : null}
    </div>
  );
}

export function RegradeDisputeForm({
  itemLabel,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  itemLabel: string;
  busy: boolean;
  error: unknown;
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState("");
  const reasonId = useId();
  const fieldTargets = useMemo<FieldErrorTargets>(
    () => ({ reason: { id: reasonId, label: "Regrade request reason" } }),
    [reasonId],
  );
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Could not file the request.");

  useEffect(() => {
    if (error) applyApiError(error, fieldTargets, "Could not file the request.");
    else clearErrors();
  }, [error, fieldTargets, applyApiError, clearErrors]);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const cleaned = reason.trim();
    if (!cleaned || busy) return;
    onSubmit(cleaned);
  }

  return (
    <form
      onSubmit={handleSubmit}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !busy) {
          e.preventDefault();
          onCancel();
        }
      }}
      className="relative mt-2 space-y-2 rounded border border-slate-200 bg-slate-50 p-3"
      aria-label={`Regrade request for ${itemLabel}`}
    >
      <button
        type="button"
        onClick={onCancel}
        disabled={busy}
        aria-label="Cancel regrade request"
        className="inline-flex min-h-6 min-w-6 items-center justify-center absolute right-1.5 top-1.5 rounded px-1.5 py-1 text-sm leading-none text-slate-600 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50"
      >
        ×
      </button>
      <label htmlFor={reasonId} className="block pr-6 text-xs font-medium text-slate-700">
        Why should this grade be reviewed? (required — visible to staff)
      </label>
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-xs text-red-700" />
      <textarea
        autoFocus
        id={reasonId}
        value={reason}
        onChange={(e) => {
          setReason(e.target.value);
          clearFieldError("reason");
        }}
        {...fieldErrorProps(reasonId, fieldErrors.reason)}
        rows={3}
        maxLength={4000}
        required
        className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
      />
      <FieldErrors id={reasonId} messages={fieldErrors.reason} className="mt-1 space-y-0.5 text-xs text-red-700" />
      <div className="flex gap-2">
        <Button
          variant="primary"
          size="xs"
          type="submit"
          disabled={busy || !reason.trim()}
        >
          {busy ? "Submitting…" : "Submit request"}
        </Button>
      </div>
    </form>
  );
}
