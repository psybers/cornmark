import {
  useEffect,
  useRef,
  useState,
  type FocusEvent as ReactFocusEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type RefObject,
} from "react";

import { AnnotationMarkdown } from "./AnnotationMarkdown";

/** Annotation shape the mark-hover tooltip needs for overlap filtering. */
export interface HoverTipAnnotation {
  id: number;
  start_offset: number;
  end_offset: number;
  body: string;
}

export interface HoverTipState<A extends HoverTipAnnotation> {
  left: number;
  top: number;
  below: boolean;
  items: A[];
}

type TipTrigger = "hover" | "focus";

interface ActiveHoverTipState<A extends HoverTipAnnotation> extends HoverTipState<A> {
  trigger: TipTrigger;
  anchorStart: number;
  anchorEnd: number;
}

const HOVER_HIDE_DELAY_MS = 160;
const TOOLTIP_SELECTOR = "[data-annotation-hover-tip]";
/** Approximate tooltip width (w-72 = 18rem = 288px) plus edge margin. */
const TIP_WIDTH = 296;

/**
 * Pure placement math for the annotation tooltip, exported for tests.
 * All inputs are relative to the viewer's positioning wrapper. The tip is
 * fixed to the annotated region (never the live cursor): it opens 8px below
 * the region when the full measured height fits there, otherwise above it
 * when that side fully fits, and when neither side fits it picks the side
 * with more space, clamped to stay inside the wrapper.
 * In above mode `top` is the tooltip's bottom edge because CSS applies
 * translateY(-100%).
 */
export function computeTipPlacement({
  regionTop,
  regionBottom,
  regionLeft,
  wrapWidth,
  wrapHeight,
  tipHeight,
}: {
  regionTop: number;
  regionBottom: number;
  regionLeft: number;
  wrapWidth: number;
  wrapHeight: number;
  tipHeight: number;
}): { left: number; top: number; below: boolean } {
  const spaceBelow = wrapHeight - regionBottom - 8;
  const spaceAbove = regionTop - 8;
  // Prefer below only when the FULL height fits there; a partial fit below
  // must not win over a complete fit above, because the clamped tip would
  // overlap the annotated region it is supposed to stay clear of.
  const fitsBelow = spaceBelow >= tipHeight;
  const fitsAbove = spaceAbove >= tipHeight;
  const below = fitsBelow || (!fitsAbove && spaceBelow >= spaceAbove);
  const maxBelowTop = Math.max(4, wrapHeight - tipHeight - 4);
  const belowTop = Math.min(Math.max(regionBottom + 8, 4), maxBelowTop);
  const minAboveBottom = Math.min(Math.max(4, wrapHeight - 4), tipHeight + 4);
  const maxAboveBottom = Math.max(minAboveBottom, wrapHeight - 4);
  const aboveBottom = Math.min(
    Math.max(regionTop - 8, minAboveBottom),
    maxAboveBottom,
  );
  return {
    left: Math.min(
      Math.max(regionLeft, 4),
      Math.max(4, wrapWidth - TIP_WIDTH),
    ),
    top: below ? belowTop : aboveBottom,
    below,
  };
}

export interface CorridorPoint {
  x: number;
  y: number;
}

/**
 * Hover-safe corridor (safe triangle/polygon) between the point where the
 * pointer left the annotated region and the tooltip box: the convex hull of
 * the exit point and the tooltip's (slightly padded) corners. While the
 * pointer travels inside this corridor it is by construction moving through
 * the area between trigger and tooltip, so a hover tip must not close even
 * when the two are horizontally or vertically far apart — the fixed 160ms
 * leaving delay alone cannot bridge hundreds of pixels for users with
 * motor impairments or magnification (WCAG 1.4.13 hoverable content).
 * Pure geometry, exported for tests.
 */
export function buildHoverCorridor(
  exit: CorridorPoint,
  tipRect: { top: number; bottom: number; left: number; right: number },
  padding = 4,
): CorridorPoint[] {
  const points: CorridorPoint[] = [
    exit,
    { x: tipRect.left - padding, y: tipRect.top - padding },
    { x: tipRect.right + padding, y: tipRect.top - padding },
    { x: tipRect.left - padding, y: tipRect.bottom + padding },
    { x: tipRect.right + padding, y: tipRect.bottom + padding },
  ];
  // Andrew's monotone chain convex hull. Interior/collinear points drop
  // out, yielding the triangle/quad spanning exit point and tooltip.
  const sorted = [...points].sort((a, b) => a.x - b.x || a.y - b.y);
  const cross = (o: CorridorPoint, a: CorridorPoint, b: CorridorPoint) =>
    (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower: CorridorPoint[] = [];
  for (const p of sorted) {
    while (
      lower.length >= 2 &&
      cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0
    ) {
      lower.pop();
    }
    lower.push(p);
  }
  const upper: CorridorPoint[] = [];
  for (const p of [...sorted].reverse()) {
    while (
      upper.length >= 2 &&
      cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0
    ) {
      upper.pop();
    }
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return lower.concat(upper);
}

/** Even-odd ray-casting point-in-polygon test, exported for tests. */
export function pointInCorridor(
  point: CorridorPoint,
  polygon: readonly CorridorPoint[],
): boolean {
  if (polygon.length < 3) return false;
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const a = polygon[i];
    const b = polygon[j];
    if (
      a.y > point.y !== b.y > point.y &&
      point.x < ((b.x - a.x) * (point.y - a.y)) / (b.y - a.y) + a.x
    ) {
      inside = !inside;
    }
  }
  return inside;
}

function inTooltip(target: unknown): boolean {
  return target instanceof Element && target.closest(TOOLTIP_SELECTOR) !== null;
}

/**
 * Track hover/focus over <mark> elements inside a source <pre> and expose
 * the floating tooltip state. `annotations` must already be scoped to the
 * displayed file (the caller filters by path/deleted).
 *
 * The implementation follows the WCAG 1.4.13 additional-content rules:
 * hover users can move into the tooltip (a leaving delay bridges small
 * gaps, and a safe corridor between the exit point and the tooltip keeps
 * the tip open while the pointer travels toward it across arbitrary
 * horizontal/vertical displacement), scrolling re-anchors rather than
 * hiding it, focus-based
 * tips remain while focus is on the mark or interactive tooltip content, and
 * Escape explicitly dismisses the tip. Pointer drags suppress hover/focus
 * popups while the user is selecting source text, so the now-hoverable box
 * does not intercept the selection. Mark elements should carry data-s /
 * data-e for the complete merged annotation range they represent, not merely
 * their own small render fragment, so overlapping notes are all included.
 */
export function useMarkHoverTip<A extends HoverTipAnnotation>(
  preRef: RefObject<HTMLElement | null>,
  wrapRef: RefObject<HTMLElement | null>,
  annotations: readonly A[] | undefined,
) {
  const [tip, setTip] = useState<ActiveHoverTipState<A> | null>(null);
  const tipRef = useRef<ActiveHoverTipState<A> | null>(null);
  const triggerRef = useRef<TipTrigger | null>(null);
  const anchorMarkRef = useRef<Element | null>(null);
  const hideTimerRef = useRef<number | null>(null);
  const suppressNextFocusRef = useRef(false);
  const pointerDownPositionRef = useRef<{ x: number; y: number } | null>(null);
  const tooltipElementRef = useRef<HTMLDivElement | null>(null);
  const corridorRef = useRef<CorridorPoint[] | null>(null);
  const lastPlacementHeightRef = useRef<number | null>(null);

  // A drag may end outside the scrollable source element. Clearing the
  // pointer-drag marker on document mouseup keeps that suppression scoped to
  // the active text-selection gesture rather than disabling future hover.
  useEffect(() => {
    function endPointerDrag() {
      pointerDownPositionRef.current = null;
    }
    document.addEventListener("mouseup", endPointerDrag);
    return () => document.removeEventListener("mouseup", endPointerDrag);
  }, []);

  // A delayed hover-hide callback must not update state after the viewer
  // unmounts (for example when switching to a binary file).
  useEffect(
    () => () => {
      if (hideTimerRef.current !== null) window.clearTimeout(hideTimerRef.current);
    },
    [],
  );

  // Hover-safe corridor tracking: after the pointer leaves a marked region,
  // moving through the corridor between the exit point and the tooltip must
  // not close the tip — the annotated region and the fixed tooltip can be
  // hundreds of pixels apart, which no leaving delay bridges reliably.
  useEffect(() => {
    function trackCorridor(e: MouseEvent) {
      const corridor = corridorRef.current;
      if (!corridor) return;
      if (triggerRef.current !== "hover" || !tipRef.current) {
        corridorRef.current = null;
        return;
      }
      if (pointInCorridor({ x: e.clientX, y: e.clientY }, corridor)) {
        // Traveling toward/around the tooltip: cancel any pending hide.
        // This also covers wobble re-entry: the corridor is retained until
        // actual dismissal or mark/tooltip entry, so a pointer that strays
        // out and back in before the leaving delay fires still cancels it —
        // important for motor-impaired users on long diagonal paths.
        clearHideTimer();
      } else if (hideTimerRef.current === null) {
        // Outside the corridor without a pending hide: start the leaving
        // delay. Re-entering the corridor cancels it again; staying outside
        // (or stopping there) lets it fire and close the tip.
        hideHoverTipSoon();
      }
    }
    document.addEventListener("mousemove", trackCorridor);
    return () => document.removeEventListener("mousemove", trackCorridor);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Height correction pass: the first placement uses a conservative height
  // estimate because the tooltip is not mounted yet. Once the real height
  // is measurable, recompute the placement if the estimate was materially
  // wrong so tall multi-annotation tips flip/clamp correctly without
  // requiring the user to scroll. Converges in one pass because the tip's
  // content — and therefore its height — does not change on repositioning.
  useEffect(() => {
    const current = tipRef.current;
    if (!current) {
      lastPlacementHeightRef.current = null;
      return;
    }
    const el = tooltipElementRef.current;
    if (!el) return;
    const actual = el.offsetHeight;
    // jsdom and hidden renderings report 0; there is nothing to correct.
    if (!actual) return;
    const used = lastPlacementHeightRef.current;
    if (used !== null && Math.abs(actual - used) < 4) return;
    const mark = resolveAnchorMark();
    if (!mark) return;
    const next = makeTip(mark, current.trigger);
    if (next) {
      anchorMarkRef.current = mark;
      commitTip(next);
    }
  });

  function commitTip(next: ActiveHoverTipState<A> | null) {
    tipRef.current = next;
    triggerRef.current = next?.trigger ?? null;
    setTip(next);
    if (!next) {
      anchorMarkRef.current = null;
      corridorRef.current = null;
    }
  }

  function clearHideTimer() {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }

  function hideHoverTipSoon() {
    clearHideTimer();
    hideTimerRef.current = window.setTimeout(() => {
      hideTimerRef.current = null;
      // A focus-triggered tip may have replaced the hover tip while the
      // bridge delay was pending; focus state owns dismissal in that case.
      if (triggerRef.current === "hover") commitTip(null);
    }, HOVER_HIDE_DELAY_MS);
  }

  function makeTip(
    mark: Element,
    trigger: TipTrigger,
  ): ActiveHoverTipState<A> | null {
    const pre = preRef.current;
    const wrap = wrapRef.current;
    if (!pre || !wrap || !pre.contains(mark)) return null;
    const s = Number((mark as HTMLElement).dataset.s);
    const en = Number((mark as HTMLElement).dataset.e);
    if (!Number.isFinite(s) || !Number.isFinite(en)) return null;
    const items = (annotations ?? []).filter(
      (a) => a.start_offset < en && a.end_offset > s,
    );
    if (items.length === 0) return null;
    const wrapRect = wrap.getBoundingClientRect();
    const preRect = pre.getBoundingClientRect();
    // Anchor to the whole merged annotation region, not the single fragment
    // under the pointer: syntax highlighting splits one range into many
    // <mark> fragments, and positioning off the hovered fragment makes the
    // tooltip follow the mouse across the region. The vertical anchor spans
    // every fragment of the range so the tip never overlaps annotated text
    // on continuation lines; horizontally it aligns to the region start.
    const fragments = Array.from(
      pre.querySelectorAll(`mark[data-s="${s}"][data-e="${en}"]`),
    );
    const rects = (fragments.length > 0 ? fragments : [mark]).map((f) =>
      f.getBoundingClientRect(),
    );
    const regionTop = Math.min(...rects.map((r) => r.top));
    const regionBottom = Math.max(...rects.map((r) => r.bottom));
    const regionStartLeft = rects[0].left;
    // Clamp the anchor to the visible part of the scrollport. Focus remains
    // on a mark even after the user scrolls that mark out of view, so using
    // its raw rectangle could move the persistent tooltip off screen.
    const visibleMarkTop = Math.min(
      Math.max(regionTop, preRect.top),
      preRect.bottom,
    );
    const visibleMarkBottom = Math.min(
      Math.max(regionBottom, preRect.top),
      preRect.bottom,
    );
    const relativeMarkTop = visibleMarkTop - wrapRect.top;
    const relativeMarkBottom = visibleMarkBottom - wrapRect.top;
    // The first pass uses a conservative estimate; once mounted, the real
    // tooltip height keeps subsequent scroll re-anchoring inside the viewer
    // and feeds the post-mount correction pass.
    const tipHeight = tooltipElementRef.current?.offsetHeight || 160;
    lastPlacementHeightRef.current = tipHeight;
    const placement = computeTipPlacement({
      regionTop: relativeMarkTop,
      regionBottom: relativeMarkBottom,
      regionLeft: regionStartLeft - wrapRect.left,
      wrapWidth: wrapRect.width,
      wrapHeight: wrapRect.height,
      tipHeight,
    });
    return {
      ...placement,
      items,
      trigger,
      anchorStart: s,
      anchorEnd: en,
    };
  }

  function showForMark(mark: Element, trigger: TipTrigger) {
    clearHideTimer();
    // Anchor to the first fragment of the merged range rather than the
    // fragment the pointer happened to cross: the position is then stable
    // no matter where the user enters the region, and Escape focus return
    // lands on the fragment that is actually keyboard-focusable.
    const firstFragment = firstFragmentOfRange(mark) ?? mark;
    const next = makeTip(firstFragment, trigger);
    anchorMarkRef.current = next ? firstFragment : null;
    commitTip(next);
  }

  function firstFragmentOfRange(mark: Element): Element | null {
    const pre = preRef.current;
    if (!pre) return null;
    const s = (mark as HTMLElement).dataset.s;
    const en = (mark as HTMLElement).dataset.e;
    if (s === undefined || en === undefined) return null;
    return pre.querySelector(`mark[data-s="${s}"][data-e="${en}"]`);
  }

  function resolveAnchorMark(): Element | null {
    const pre = preRef.current;
    const current = tipRef.current;
    if (!pre || !current) return null;
    const direct = anchorMarkRef.current;
    if (direct?.isConnected && pre.contains(direct)) return direct;
    // Syntax highlighting can rebuild the source DOM after the tip opens.
    // Recover the first fragment for the same merged range so scrolling and
    // Escape-in-tooltip behavior still have a coherent anchor.
    const replacement = pre.querySelector(
      `mark[data-s="${current.anchorStart}"][data-e="${current.anchorEnd}"]`,
    );
    if (replacement) anchorMarkRef.current = replacement;
    return replacement;
  }

  function onPreMouseDown(e: ReactMouseEvent<HTMLElement>) {
    if (e.button !== 0) return;
    pointerDownPositionRef.current = { x: e.clientX, y: e.clientY };
  }

  function onPreMouseMove(e: ReactMouseEvent<HTMLElement>) {
    const down = pointerDownPositionRef.current;
    if (!down || (e.buttons & 1) === 0) return;
    const distance = Math.hypot(e.clientX - down.x, e.clientY - down.y);
    if (distance < 4) return;
    // Once a pointer drag is unmistakable, treat it as a text-selection
    // gesture. The visible tooltip must not capture mouseup or obstruct the
    // expanding selection; hover can resume after the gesture ends.
    if (triggerRef.current === "hover") commitTip(null);
  }

  function onMouseOver(e: ReactMouseEvent<HTMLElement>) {
    if (pointerDownPositionRef.current) return;
    // Keyboard focus takes precedence when both input modalities are present;
    // otherwise moving the mouse across unrelated code could replace the
    // focused annotation's keyboard-exposed content.
    if (triggerRef.current === "focus") return;
    const mark = (e.target as HTMLElement).closest?.("mark");
    if (!mark) return;
    // Back over a trigger: the exit corridor no longer applies.
    corridorRef.current = null;
    // Keep the open tooltip fixed while the pointer moves across fragments
    // of the same merged annotation range: re-anchoring per fragment makes
    // the popover follow the mouse and jump around the highlighted region.
    const current = tipRef.current;
    if (
      current &&
      current.anchorStart === Number((mark as HTMLElement).dataset.s) &&
      current.anchorEnd === Number((mark as HTMLElement).dataset.e)
    ) {
      clearHideTimer();
      return;
    }
    showForMark(mark, "hover");
  }

  // Keyboard parity (WCAG 2.1.1): focusable marks reveal the same tip on
  // focus as on hover. React focus events bubble, so the handlers live on
  // the pre; blur hides the tip unless focus moves to another mark or into
  // interactive content inside the tooltip itself.
  function onFocusIn(e: ReactFocusEvent<HTMLElement>) {
    // Focus caused by an in-progress pointer drag is selection interaction,
    // not keyboard exploration; do not open a focus tooltip behind the drag.
    if (pointerDownPositionRef.current) return;
    if (suppressNextFocusRef.current) {
      suppressNextFocusRef.current = false;
      return;
    }
    const mark = (e.target as HTMLElement).closest?.("mark");
    if (!mark) return;
    showForMark(mark, "focus");
  }

  function onFocusOut(e: ReactFocusEvent<HTMLElement>) {
    const next = e.relatedTarget;
    if (
      next instanceof Element &&
      next.closest("mark") &&
      preRef.current?.contains(next)
    ) {
      return; // moving into another mark; onFocusIn updates the tip
    }
    if (inTooltip(next)) {
      return; // links in hoverable tooltip content remain keyboard reachable
    }
    commitTip(null);
  }

  function onMouseOut(e: ReactMouseEvent<HTMLElement>) {
    const next = e.relatedTarget;
    if (
      next instanceof Element &&
      next.closest("mark") &&
      preRef.current?.contains(next)
    ) {
      return; // moving into another mark; onMouseOver updates the tip
    }
    if (triggerRef.current === "hover") {
      // Open a hover-safe corridor between the exit point and the tooltip:
      // the tip is anchored at the region start, possibly hundreds of
      // horizontal pixels away from where the pointer leaves the region, so
      // the leaving delay alone cannot bridge the gap. While the pointer
      // travels inside this corridor the document mousemove tracker keeps
      // cancelling the hide; entering the tooltip cancels it as before.
      const el = tooltipElementRef.current;
      if (el) {
        corridorRef.current = buildHoverCorridor(
          { x: e.clientX, y: e.clientY },
          el.getBoundingClientRect(),
        );
      }
      hideHoverTipSoon();
    }
  }

  function onTooltipMouseEnter() {
    corridorRef.current = null;
    clearHideTimer();
  }

  function onTooltipMouseLeave() {
    if (triggerRef.current === "hover") hideHoverTipSoon();
  }

  function onTooltipBlur(e: ReactFocusEvent<HTMLElement>) {
    const next = e.relatedTarget;
    if (next instanceof Node && e.currentTarget.contains(next)) return;
    if (
      next instanceof Element &&
      next.closest("mark") &&
      preRef.current?.contains(next)
    ) {
      return;
    }
    if (triggerRef.current === "focus") commitTip(null);
  }

  function onTooltipKeyDown(e: ReactKeyboardEvent<HTMLElement>) {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    const focusInside = e.currentTarget.contains(document.activeElement);
    const anchor = resolveAnchorMark();
    commitTip(null);
    if (focusInside && anchor instanceof HTMLElement) {
      // Do not let returning focus immediately reopen the just-dismissed tip.
      suppressNextFocusRef.current = true;
      anchor.focus();
    }
  }

  function dismiss() {
    clearHideTimer();
    commitTip(null);
  }

  /**
   * Scrolling is not dismissal: browser focus scrolling otherwise makes
   * keyboard-triggered tips vanish immediately, and WCAG 1.4.13 requires
   * hover/focus additional content to remain until the trigger is removed.
   * Re-anchor against the same merged range after the scroll instead.
   */
  function handleScroll() {
    const current = tipRef.current;
    if (!current) return;
    const mark = resolveAnchorMark();
    if (!mark) return;
    const next = makeTip(mark, current.trigger);
    if (next) {
      anchorMarkRef.current = mark;
      commitTip(next);
    }
  }

  const tipHandlers = {
    onMouseEnter: onTooltipMouseEnter,
    onMouseLeave: onTooltipMouseLeave,
    onBlur: onTooltipBlur,
    onKeyDown: onTooltipKeyDown,
  };

  return {
    tip,
    onPreMouseDown,
    onPreMouseMove,
    onMouseOver,
    onMouseOut,
    onFocusIn,
    onFocusOut,
    handleScroll,
    tipHandlers,
    tooltipElementRef,
    dismiss,
  };
}

/**
 * Floating tooltip box rendered inside the viewer's relative wrapper.
 * `authorOf` optionally supplies a title-strip label per item; omit it
 * (learner view) to render bodies only.
 */
export function AnnotationHoverTip<A extends HoverTipAnnotation>({
  tip,
  authorOf,
  id,
  onMouseEnter,
  onMouseLeave,
  onBlur,
  onKeyDown,
  tooltipElementRef,
}: {
  tip: HoverTipState<A> | null;
  authorOf?: (item: A) => string | null | undefined;
  /** Stable id referenced by focusable marks' aria-describedby. The
   * container is always rendered (empty when no tip is shown) so the
   * reference never dangles. */
  id?: string;
  onMouseEnter?: (e: ReactMouseEvent<HTMLDivElement>) => void;
  onMouseLeave?: (e: ReactMouseEvent<HTMLDivElement>) => void;
  onBlur?: (e: ReactFocusEvent<HTMLDivElement>) => void;
  onKeyDown?: (e: ReactKeyboardEvent<HTMLDivElement>) => void;
  tooltipElementRef?: RefObject<HTMLDivElement | null>;
}) {
  if (!tip) {
    // Keep the description target mounted so aria-describedby on marks
    // never points at a missing element, but do not expose an empty
    // tooltip landmark/role to assistive technology.
    return <div id={id} className="absolute" />;
  }
  return (
    <div
      ref={tooltipElementRef}
      id={id}
      role="tooltip"
      data-annotation-hover-tip
      className="absolute z-20 max-h-64 w-72 max-w-[calc(100%-0.5rem)] overflow-auto rounded-md border border-slate-200 bg-white text-xs shadow-lg"
      style={{
        left: tip.left,
        top: tip.top,
        transform: tip.below ? undefined : "translateY(-100%)",
      }}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      onBlur={onBlur}
      onKeyDown={onKeyDown}
    >
      {tip.items.map((a, i) => {
        const author = authorOf?.(a);
        return (
          <div key={a.id} className={i > 0 ? "border-t border-slate-200" : ""}>
            {author !== undefined ? (
              <p className="bg-slate-100 px-2.5 py-1 text-[11px] font-medium text-slate-600">
                {author ?? "Unknown author"}
              </p>
            ) : null}
            <div className="p-2.5 text-slate-800">
              <AnnotationMarkdown text={a.body} />
            </div>
          </div>
        );
      })}
    </div>
  );
}
