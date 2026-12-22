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

function inTooltip(target: unknown): boolean {
  return target instanceof Element && target.closest(TOOLTIP_SELECTOR) !== null;
}

/**
 * Track hover/focus over <mark> elements inside a source <pre> and expose
 * the floating tooltip state. `annotations` must already be scoped to the
 * displayed file (the caller filters by path/deleted).
 *
 * The implementation follows the WCAG 1.4.13 additional-content rules:
 * hover users can move into the tooltip (a short leaving delay bridges the
 * positioning gap), scrolling re-anchors rather than hiding it, focus-based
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

  function commitTip(next: ActiveHoverTipState<A> | null) {
    tipRef.current = next;
    triggerRef.current = next?.trigger ?? null;
    setTip(next);
    if (!next) anchorMarkRef.current = null;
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
    const markRect = mark.getBoundingClientRect();
    // Clamp the anchor to the visible part of the scrollport. Focus remains
    // on a mark even after the user scrolls that mark out of view, so using
    // its raw rectangle could move the persistent tooltip off screen.
    const visibleMarkTop = Math.min(
      Math.max(markRect.top, preRect.top),
      preRect.bottom,
    );
    const visibleMarkBottom = Math.min(
      Math.max(markRect.bottom, preRect.top),
      preRect.bottom,
    );
    const relativeMarkTop = visibleMarkTop - wrapRect.top;
    const relativeMarkBottom = visibleMarkBottom - wrapRect.top;
    // The first pass uses a conservative estimate; once mounted, the real
    // tooltip height keeps subsequent scroll re-anchoring inside the viewer.
    const tipHeight = tooltipElementRef.current?.offsetHeight || 160;
    const spaceBelow = wrapRect.height - relativeMarkBottom - 8;
    const spaceAbove = relativeMarkTop - 8;
    const below =
      spaceBelow >= Math.min(tipHeight, 128) || spaceBelow >= spaceAbove;
    const maxBelowTop = Math.max(4, wrapRect.height - tipHeight - 4);
    const belowTop = Math.min(
      Math.max(relativeMarkBottom + 8, 4),
      maxBelowTop,
    );
    // In above mode `top` is the tooltip's bottom edge because CSS applies
    // translateY(-100%).
    const minAboveBottom = Math.min(
      Math.max(4, wrapRect.height - 4),
      tipHeight + 4,
    );
    const maxAboveBottom = Math.max(minAboveBottom, wrapRect.height - 4);
    const aboveBottom = Math.min(
      Math.max(relativeMarkTop - 8, minAboveBottom),
      maxAboveBottom,
    );
    return {
      left: Math.min(
        Math.max(markRect.left - wrapRect.left, 4),
        Math.max(4, wrapRect.width - 296),
      ),
      top: below ? belowTop : aboveBottom,
      below,
      items,
      trigger,
      anchorStart: s,
      anchorEnd: en,
    };
  }

  function showForMark(mark: Element, trigger: TipTrigger) {
    clearHideTimer();
    const next = makeTip(mark, trigger);
    anchorMarkRef.current = next ? mark : null;
    commitTip(next);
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
      // There is intentionally a visual gap between mark and tooltip. The
      // delay lets pointer users cross it; entering the tooltip cancels this.
      hideHoverTipSoon();
    }
  }

  function onTooltipMouseEnter() {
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
    // never points at a missing element.
    return <div id={id} role="tooltip" className="absolute" />;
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
