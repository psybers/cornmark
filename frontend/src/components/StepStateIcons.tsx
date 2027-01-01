/**
 * Workflow-step state glyphs shared by the overview PhaseStepper and the
 * course sub-navigation. All four are aria-hidden decoration: the state
 * they reinforce is always present as (visually-hidden) text, so nothing
 * depends on the glyph, its color, or its shape alone.
 */

export function LockGlyph() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className="mr-0.5 inline-block h-3 w-3 align-[-0.1em]"
      fill="currentColor"
    >
      <path d="M8 1a3 3 0 0 0-3 3v2H4a1 1 0 0 0-1 1v7a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1h-1V4a3 3 0 0 0-3-3Zm-1.5 3a1.5 1.5 0 1 1 3 0v2h-3V4Z" />
    </svg>
  );
}

/** Filled circle with a check: the step's work is complete. */
export function DoneGlyph() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className="mr-1 inline-block h-3.5 w-3.5 align-[-0.15em] text-emerald-600"
    >
      <circle cx="8" cy="8" r="8" fill="currentColor" />
      <path
        d="m4.5 8.2 2.3 2.3 4.7-4.7"
        fill="none"
        stroke="#fff"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Filled circle with a right arrow: the step is the current actionable one. */
export function CurrentGlyph() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className="mr-1 inline-block h-3.5 w-3.5 align-[-0.15em] text-blue-600"
    >
      <circle cx="8" cy="8" r="8" fill="currentColor" />
      <path
        d="M4.75 8h5.5M8.2 4.9L11.25 8l-3.05 3.1"
        fill="none"
        stroke="#fff"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Unfilled circle with a right arrow: reachable, but not the current step. */
export function AvailableGlyph() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className="mr-1 inline-block h-3.5 w-3.5 align-[-0.15em] text-blue-600"
    >
      <circle
        cx="8"
        cy="8"
        r="7"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
      />
      <path
        d="M4.75 8h5.5M8.2 4.9L11.25 8l-3.05 3.1"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
