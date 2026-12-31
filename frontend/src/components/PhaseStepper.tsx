import { InlineRouterLink } from "./InlineLink";
import { AvailableGlyph, CurrentGlyph, DoneGlyph, LockGlyph } from "./StepStateIcons";

export interface PhaseStep {
  to: string;
  label: string;
  enabled?: boolean;
  /**
   * Completion signal for progression-tracked steps: true shows the
   * completed glyph and false the current-step glyph. Undefined means the
   * step has no server completion signal and renders plain while available.
   * Locked steps always show the lock regardless of this value.
   */
  done?: boolean;
  /**
   * Whether an incomplete tracked step is the workflow's next action. When
   * false, the step remains navigable but renders the unfilled available
   * arrow instead of the filled current-step arrow. Omission preserves the
   * default: every available incomplete tracked step is current.
   */
  current?: boolean;
  /**
   * How to unblock this step, phrased as a short imperative ("Upload an
   * exam template"). Only the first unavailable step's hint is rendered as
   * visible text: it is the actionable blocker, and later steps are locked
   * transitively behind it, which the ordered pipeline already conveys.
   */
  hint?: string;
}

/**
 * Ordered workflow-phase navigation (Outline → … → Review). Available
 * phases are links; those with server completion signals carry the shared
 * completed/current glyphs, while unavailable phases are greyed, locked
 * steps whose position in the pipeline shows what must happen first. The
 * first incomplete step's remediation hint is persistent visible text below
 * the pipeline — keyboard, touch, and screen-reader users cannot rely on a
 * `title` tooltip on an unfocusable element (A11Y-25) — and every state
 * carries visually-hidden text for screen readers.
 */
export function PhaseStepper({
  steps,
  label = "Workflow phases",
}: {
  steps: PhaseStep[];
  label?: string;
}) {
  const blockerIndex = steps.findIndex((s) => s.enabled === false);
  const blocker = blockerIndex >= 0 ? steps[blockerIndex] : undefined;
  return (
    <div>
      <ol
        aria-label={label}
        className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5"
      >
        {steps.map((step, i) => {
          const enabled = step.enabled !== false;
          const isBlocker = i === blockerIndex;
          const state = !enabled
            ? "locked"
            : step.done === true
              ? "done"
              : step.done === false
                ? step.current === false
                  ? "available"
                  : "current"
                : undefined;
          return (
            <li
              key={step.label}
              className="flex items-center gap-1.5 whitespace-nowrap"
            >
              {i > 0 ? (
                <span aria-hidden="true" className="text-slate-300">
                  ›
                </span>
              ) : null}
              {enabled ? (
                <InlineRouterLink to={step.to} className="relative">
                  {state === "done" ? (
                    <DoneGlyph />
                  ) : state === "current" ? (
                    <CurrentGlyph />
                  ) : state === "available" ? (
                    <AvailableGlyph />
                  ) : null}
                  {step.label}
                  {state === "done" ? (
                    <> <span className="sr-only">(completed)</span></>
                  ) : state === "current" ? (
                    <> <span className="sr-only">(current step)</span></>
                  ) : state === "available" ? (
                    <> <span className="sr-only">(available)</span></>
                  ) : null}
                </InlineRouterLink>
              ) : (
                /* `relative` keeps the absolutely-positioned sr-only reason
                   inside the scroll-clipped table cell; without a positioned
                   ancestor it escapes overflow clipping and widens the page
                   at narrow viewports. */
                <span
                  className="relative cursor-not-allowed text-slate-600"
                  aria-disabled="true"
                >
                  <LockGlyph />
                  {step.label}
                  {" "}
                  <span className="sr-only">
                    {isBlocker && step.hint
                      ? `(locked: ${step.hint})`
                      : "(locked: complete the earlier phases first)"}
                  </span>
                </span>
              )}
            </li>
          );
        })}
      </ol>
      {blocker?.hint ? (
        <div className="mt-0.5 text-xs text-slate-600">{blocker.hint}</div>
      ) : null}
    </div>
  );
}
