import { useCallback, useState } from "react";

/**
 * Shared keyboard contract for the spatial region editors (A11Y-03,
 * A11Y-19): the exam/PDF template region editors and the quiz
 * option-regions editor. One coherent model everywhere:
 *
 *  - **Arrow keys** move the focused region one step (0.005 in the
 *    editor's normalized 0–1 coordinate space) in the arrow direction.
 *  - **Shift + arrow keys** resize the region's bottom-right (se)
 *    corner: ArrowRight/ArrowDown grow width/height, ArrowLeft/ArrowUp
 *    shrink them. Shift is the resize modifier because it is the
 *    shipped partial contract of the option-regions editor; it does
 *    not collide with browser or AT shortcuts (plain shift+arrows are
 *    text-selection keys only inside text-editing contexts, which
 *    region boxes are not). Note the grading PDF viewer uses Shift for
 *    *larger pan steps* — a viewer convention, not an editing one; the
 *    editing contract keeps plain arrows at a single precise step and
 *    leaves large/exact adjustments to the numeric inputs, which are
 *    the precise-form equivalent required for spatial editing.
 *  - **Delete** or **Backspace** removes the focused region.
 *  - **Escape** deselects (blurs) the region. Tab/Shift+Tab always
 *    move focus normally — there is never a keyboard trap.
 *
 * Regions are focusable `role="group"` elements with
 * `aria-roledescription="editable region"` — truthful semantics for a
 * 2D spatial editing target, replacing the earlier `role="button"`
 * misuse: the region is not a one-shot activation control, and no
 * ARIA role models 2D move/resize directly. The accessible name
 * carries the region's identity and live coordinates/dimensions, and
 * `aria-describedby` points at the visible keyboard instructions.
 * Consequential changes (creation, movement, resize, deletion,
 * reordering) are announced through one polite live region per editor.
 * The numeric x/y/width/height inputs are the precise non-spatial
 * equivalent for every operation; the keyboard spatial editing and the
 * pointer gestures are convenience paths over the same state.
 */

/** One keyboard move/resize step in normalized page coordinates. */
export const REGION_KEY_STEP = 0.005;

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

/** Arrow-key deltas for the shared contract; null for non-arrow keys. */
export function arrowKeyDelta(key: string): [number, number] | null {
  switch (key) {
    case "ArrowLeft":
      return [-REGION_KEY_STEP, 0];
    case "ArrowRight":
      return [REGION_KEY_STEP, 0];
    case "ArrowUp":
      return [0, -REGION_KEY_STEP];
    case "ArrowDown":
      return [0, REGION_KEY_STEP];
    default:
      return null;
  }
}

/** Move a normalized [x, y, w, h] rect by (dx, dy), clamped to the page. */
export function nudgeRect(rect: number[], dx: number, dy: number): number[] {
  const [x, y, w, h] = rect;
  return [
    clamp(x + dx, 0, 1 - w),
    clamp(y + dy, 0, 1 - h),
    w,
    h,
  ];
}

/** Resize a normalized rect's bottom-right corner by (dx, dy), clamped
 * to the page and to ``min`` size. Matches the option editor's shipped
 * Shift+arrow behavior; positive dx/dy grow width/height. */
export function resizeRectSE(
  rect: number[],
  dx: number,
  dy: number,
  min: number,
): number[] {
  const [x, y, w, h] = rect;
  return [
    x,
    y,
    clamp(w + dx, min, 1 - x),
    clamp(h + dy, min, 1 - y),
  ];
}

/** Compact human-readable geometry for names and announcements. */
export function describeRect(rect: number[]): string {
  const f = (v: number) => (Math.round(v * 1000) / 1000).toFixed(3);
  return `x ${f(rect[0])}, y ${f(rect[1])}, width ${f(rect[2])}, height ${f(rect[3])}`;
}

/** Visible keyboard-instructions wording shared by all region editors,
 * so the documented contract is identical on every surface. */
export const REGION_KEYBOARD_INSTRUCTIONS =
  "Keyboard: Tab to a region, then use arrow keys to move it, " +
  "Shift + arrow keys to resize it, Delete or Backspace to remove it, " +
  "and Escape to deselect it. Every region can also be placed exactly " +
  "with the numeric x/y/width/height inputs.";

/** Polite live-region announcer matching the repo's existing
 * screen-reader announcement pattern (GradingPage): a keyed span so
 * repeated identical messages still re-announce. One per editor. */
export function usePoliteAnnouncer() {
  const [message, setMessage] = useState<{ n: number; text: string }>({
    n: 0,
    text: "",
  });
  const announce = useCallback((text: string) => {
    setMessage((m) => ({ n: m.n + 1, text }));
  }, []);
  return { announce, announcement: message };
}

/** The live-region element for usePoliteAnnouncer. */
export function PoliteLiveRegion({
  announcement,
}: {
  announcement: { n: number; text: string };
}) {
  return (
    <div aria-live="polite" className="sr-only">
      <span key={announcement.n}>{announcement.text}</span>
    </div>
  );
}
