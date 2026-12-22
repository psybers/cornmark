import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type HTMLAttributes,
  type ReactNode,
  type RefObject,
} from "react";

/**
 * A11Y-20: when a clipped container's content overflows, keyboard-only users
 * must be able to focus the container and scroll it with the keyboard. This
 * hook observes the element and reports whether it is currently scrollable so
 * callers can put it in the tab order only while content is actually clipped
 * (avoiding useless tab stops on containers that fit fully).
 *
 * ResizeObserver covers element/container size changes; MutationObserver
 * covers async content growth inside a fixed-size container. When neither is
 * available (very old browsers, test environments), we conservatively treat
 * the region as scrollable so keyboard access is never lost.
 */
export function useScrollableFocus<T extends HTMLElement>(
  additionalRefs?: (RefObject<T | null> | undefined)[],
): {
  ref: (el: T | null) => void;
  scrollable: boolean;
} {
  const innerRef = useRef<T | null>(null);
  const extraRefsRef = useRef(additionalRefs);
  useEffect(() => {
    extraRefsRef.current = additionalRefs;
  });
  // Callback ref composing any existing refs the caller already relies on
  // (zoom/pan scroll refs, annotation viewer refs, ...).
  const ref = useCallback((el: T | null) => {
    innerRef.current = el;
    extraRefsRef.current?.forEach((r) => {
      if (r) r.current = el;
    });
  }, []);
  // When neither observer API exists we cannot detect overflow at all, so
  // conservatively stay focusable: clipped content must never be unreachable.
  const [scrollable, setScrollable] = useState(
    () =>
      typeof ResizeObserver === "undefined" &&
      typeof MutationObserver === "undefined",
  );

  useEffect(() => {
    const el = innerRef.current;
    if (!el) return;
    const check = () => {
      setScrollable(
        el.scrollWidth > el.clientWidth + 1 ||
          el.scrollHeight > el.clientHeight + 1,
      );
    };
    const ro =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(check);
    ro?.observe(el);
    const mo =
      typeof MutationObserver === "undefined"
        ? null
        : new MutationObserver(check);
    mo?.observe(el, { childList: true, subtree: true, characterData: true });
    // ResizeObserver fires once when observation starts, covering the initial
    // measurement; when only MutationObserver is available, measure after the
    // initial paint instead (avoiding a synchronous state update cascade).
    if (!ro && mo) {
      const raf = requestAnimationFrame(check);
      return () => {
        mo.disconnect();
        cancelAnimationFrame(raf);
      };
    }
    return () => {
      ro?.disconnect();
      mo?.disconnect();
    };
  }, []);

  return { ref, scrollable };
}

type ScrollablePreProps = {
  /** Accessible name describing the clipped output, e.g. "Standard output". */
  label: string;
  children: ReactNode;
} & HTMLAttributes<HTMLPreElement>;

/**
 * Returns true when the event target is inside one of the keyboard-focusable
 * scroll regions defined here. Global document-level keydown handlers (page
 * stepping, annotation navigation, ...) must bail out in that case so their
 * preventDefault does not defeat arrow-key scrolling inside the region.
 */
export function isInsideScrollRegion(target: unknown): boolean {
  return (
    target instanceof Element &&
    Boolean(target.closest?.("[data-scroll-region]"))
  );
}

/**
 * A11Y-20: `<pre>` variant of ScrollRegion for source/output viewers. Keeps
 * preformatted-text semantics while making clipped output keyboard-scrollable
 * only when it actually overflows.
 */
export function ScrollablePre({
  label,
  children,
  className,
  ...rest
}: ScrollablePreProps) {
  const { ref, scrollable } = useScrollableFocus<HTMLPreElement>();
  return (
    <pre
      ref={ref}
      role="region"
      aria-label={label}
      data-scroll-region=""
      tabIndex={scrollable ? 0 : undefined}
      className={className}
      {...rest}
    >
      {children}
    </pre>
  );
}

type ScrollableListProps = {
  /** Accessible name describing the clipped list, e.g. "Grading history". */
  label: string;
  children: ReactNode;
} & HTMLAttributes<HTMLUListElement>;

/**
 * A11Y-20: `<ul>` variant of ScrollRegion. The implicit list role is kept
 * (list semantics are preserved for screen readers) and the accessible name
 * is applied directly, which the list role supports. Becomes focusable only
 * while content overflows.
 */
export function ScrollableList({
  label,
  children,
  className,
  ...rest
}: ScrollableListProps) {
  const { ref, scrollable } = useScrollableFocus<HTMLUListElement>();
  return (
    <ul
      ref={ref}
      aria-label={label}
      data-scroll-region=""
      tabIndex={scrollable ? 0 : undefined}
      className={className}
      {...rest}
    >
      {children}
    </ul>
  );
}

type ScrollRegionProps = {
  /** Accessible name describing the clipped content, e.g. "Quiz list table". */
  label: string;
  children: ReactNode;
} & HTMLAttributes<HTMLDivElement>;

/**
 * A11Y-20: shared accessible scroll container. Renders a labelled region that
 * becomes keyboard-focusable only while its content actually overflows, so
 * keyboard users can scroll clipped tables/output but are not burdened with
 * useless tab stops when everything fits. Visible focus comes from the global
 * `:focus-visible` ring for `[tabindex]` elements in index.css.
 *
 * Table row/column semantics are preserved because the table markup inside is
 * untouched; this wrapper only provides scrolling and keyboard access.
 */
export function ScrollRegion({
  label,
  children,
  className,
  ...rest
}: ScrollRegionProps) {
  const { ref, scrollable } = useScrollableFocus<HTMLDivElement>();
  return (
    <div
      ref={ref}
      role="region"
      aria-label={label}
      data-scroll-region=""
      tabIndex={scrollable ? 0 : undefined}
      className={className}
      {...rest}
    >
      {children}
    </div>
  );
}
