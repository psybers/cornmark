import {
  useState,
  type FocusEvent as ReactFocusEvent,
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

/**
 * Track hover over <mark> elements inside a source <pre> and expose the
 * floating tooltip state. `annotations` must already be scoped to the
 * displayed file (the caller filters by path/deleted). Position is
 * locked at first show; contents update while moving between marks, and
 * the tip hides when the mouse leaves marks entirely or `dismiss()` is
 * called (e.g. on scroll).
 */
export function useMarkHoverTip<A extends HoverTipAnnotation>(
  preRef: RefObject<HTMLElement | null>,
  wrapRef: RefObject<HTMLElement | null>,
  annotations: readonly A[] | undefined,
) {
  const [tip, setTip] = useState<HoverTipState<A> | null>(null);

  function showForMark(mark: Element) {
    const pre = preRef.current;
    const wrap = wrapRef.current;
    if (!pre || !wrap || !pre.contains(mark)) return;
    const s = Number((mark as HTMLElement).dataset.s);
    const en = Number((mark as HTMLElement).dataset.e);
    if (!Number.isFinite(s) || !Number.isFinite(en)) return;
    const items = (annotations ?? []).filter(
      (a) => a.start_offset < en && a.end_offset > s,
    );
    if (items.length === 0) {
      setTip(null);
      return;
    }
    const wrapRect = wrap.getBoundingClientRect();
    const markRect = mark.getBoundingClientRect();
    setTip((prev) =>
      prev
        ? { ...prev, items }
        : {
            left: Math.min(
              Math.max(markRect.left - wrapRect.left, 4),
              Math.max(4, wrapRect.width - 296),
            ),
            top:
              markRect.top - wrapRect.top <= 140
                ? markRect.bottom - wrapRect.top + 8
                : markRect.top - wrapRect.top - 8,
            below: markRect.top - wrapRect.top <= 140,
            items,
          },
    );
  }

  function onMouseOver(e: ReactMouseEvent<HTMLElement>) {
    const mark = (e.target as HTMLElement).closest?.("mark");
    if (!mark) return;
    showForMark(mark);
  }

  // Keyboard parity (WCAG 2.1.1): focusable marks reveal the same tip on
  // focus as on hover. React focus events bubble, so the handlers live on
  // the pre; blur hides the tip unless focus moves to another mark inside.
  function onFocusIn(e: ReactFocusEvent<HTMLElement>) {
    const mark = (e.target as HTMLElement).closest?.("mark");
    if (!mark) return;
    showForMark(mark);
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
    setTip(null);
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
    setTip(null);
  }

  function dismiss() {
    setTip(null);
  }

  return { tip, onMouseOver, onMouseOut, onFocusIn, onFocusOut, dismiss };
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
}: {
  tip: HoverTipState<A> | null;
  authorOf?: (item: A) => string | null | undefined;
  /** Stable id referenced by focusable marks' aria-describedby. The
   * container is always rendered (empty when no tip is shown) so the
   * reference never dangles. */
  id?: string;
}) {
  if (!tip) {
    // Keep the description target mounted so aria-describedby on marks
    // never points at a missing element.
    return <div id={id} role="tooltip" className="absolute" />;
  }
  return (
    <div
      id={id}
      role="tooltip"
      className="pointer-events-none absolute z-20 w-72 max-w-[calc(100%-0.5rem)] overflow-hidden rounded-md border border-slate-200 bg-white text-xs shadow-lg"
      style={{
        left: tip.left,
        top: tip.top,
        transform: tip.below ? undefined : "translateY(-100%)",
      }}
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
