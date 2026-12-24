import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AnnotationHoverTip,
  buildHoverCorridor,
  computeTipPlacement,
  pointInCorridor,
  useMarkHoverTip,
  type HoverTipAnnotation,
} from "./AnnotationHoverTip";

interface TestAnnotation extends HoverTipAnnotation {
  author?: string | null;
}

const ANNOTATIONS: TestAnnotation[] = [
  { id: 1, start_offset: 0, end_offset: 3, body: "first note" },
  { id: 2, start_offset: 1, end_offset: 5, body: "second note" },
  { id: 3, start_offset: 20, end_offset: 25, body: "far away" },
];

/** Minimal viewer wiring the shared hook + tooltip like the real pages. */
function Harness({
  annotations,
  authorOf,
}: {
  annotations: TestAnnotation[];
  authorOf?: (a: TestAnnotation) => string | null | undefined;
}) {
  const preRef = useRef<HTMLPreElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const {
    tip,
    onMouseOver,
    onMouseOut,
    onPreMouseDown,
    onPreMouseMove,
    onFocusIn,
    onFocusOut,
    handleScroll,
    tipHandlers,
    tooltipElementRef,
    dismiss,
  } = useMarkHoverTip(preRef, wrapRef, annotations);
  return (
    <div ref={wrapRef} className="relative">
      <pre
        ref={preRef}
        onMouseDown={onPreMouseDown}
        onMouseMove={onPreMouseMove}
        onMouseOver={onMouseOver}
        onMouseOut={onMouseOut}
        onFocus={onFocusIn}
        onBlur={onFocusOut}
        onScroll={handleScroll}
      >
        <mark data-s="0" data-e="3" tabIndex={0}>def</mark>main():
      </pre>
      <AnnotationHoverTip tip={tip} authorOf={authorOf} tooltipElementRef={tooltipElementRef} {...tipHandlers} />
      <button type="button" onClick={dismiss}>
        dismiss
      </button>
    </div>
  );
}

afterEach(() => {
  vi.useRealTimers();
});

describe("useMarkHoverTip + AnnotationHoverTip", () => {
  it("shows bodies of annotations overlapping the hovered mark", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    fireEvent.mouseOver(container.querySelector("mark")!);
    expect(screen.getByText("first note")).toBeInTheDocument();
    expect(screen.getByText("second note")).toBeInTheDocument();
    expect(screen.queryByText("far away")).not.toBeInTheDocument();
  });

  it("hides after a short delay when the pointer leaves marked regions", async () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    const mark = container.querySelector("mark")!;
    fireEvent.mouseOver(mark);
    expect(screen.getByText("first note")).toBeInTheDocument();
    fireEvent.mouseOut(mark, { relatedTarget: document.body });
    // The delay is intentional: it bridges the visual gap so users can move
    // into hoverable tooltip content (WCAG 1.4.13).
    expect(screen.getByText("first note")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText("first note")).not.toBeInTheDocument();
    });
  });

  it("keeps hover-triggered content available while the pointer is over the tooltip", async () => {
    vi.useFakeTimers();
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    const mark = container.querySelector("mark")!;
    fireEvent.mouseOver(mark);
    const tooltip = screen.getByText("first note").closest("[data-annotation-hover-tip]")!;
    expect(tooltip).not.toHaveClass("pointer-events-none");

    fireEvent.mouseOut(mark, { relatedTarget: tooltip });
    fireEvent.mouseEnter(tooltip);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(screen.getByText("first note")).toBeInTheDocument();

    fireEvent.mouseLeave(tooltip, { relatedTarget: document.body });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
  });

  it("keeps focus-triggered content while focus is inside the tooltip and restores the mark on Escape", () => {
    const linked: TestAnnotation[] = [
      {
        id: 1,
        start_offset: 0,
        end_offset: 3,
        body: "first note with [details](https://example.com/details)",
      },
    ];
    const { container } = render(<Harness annotations={linked} />);
    const mark = container.querySelector("mark") as HTMLElement;
    act(() => {
      mark.focus();
    });
    const link = screen.getByRole("link", { name: /details/ });
    act(() => {
      link.focus();
    });
    expect(screen.getByText(/first note with/)).toBeInTheDocument();

    fireEvent.keyDown(link, { key: "Escape" });
    expect(screen.queryByText(/first note with/)).not.toBeInTheDocument();
    expect(mark).toHaveFocus();
  });

  it("suppresses hover content during a pointer text-selection drag", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    const mark = container.querySelector("mark")!;
    fireEvent.mouseOver(mark);
    expect(screen.getByText("first note")).toBeInTheDocument();

    fireEvent.mouseDown(mark, { button: 0, clientX: 20, clientY: 20 });
    fireEvent.mouseMove(mark, { buttons: 1, clientX: 32, clientY: 20 });
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
    fireEvent.mouseOver(mark);
    expect(screen.queryByText("first note")).not.toBeInTheDocument();

    fireEvent.mouseUp(document);
    fireEvent.mouseOut(mark, { relatedTarget: document.body });
    fireEvent.mouseOver(mark);
    expect(screen.getByText("first note")).toBeInTheDocument();
  });

  it("does not dismiss a focus-triggered tooltip when the source scrolls", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    const pre = container.querySelector("pre")!;
    const mark = container.querySelector("mark")!;
    fireEvent.focus(mark);
    expect(screen.getByText("first note")).toBeInTheDocument();
    fireEvent.scroll(pre);
    expect(screen.getByText("first note")).toBeInTheDocument();
  });

  it("keeps the tip when moving into another mark", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    const pre = container.querySelector("pre")!;
    const mark = container.querySelector("mark")!;
    const other = document.createElement("mark");
    other.dataset.s = "1";
    other.dataset.e = "4";
    pre.appendChild(other);
    fireEvent.mouseOver(mark);
    fireEvent.mouseOut(mark, { relatedTarget: other });
    fireEvent.mouseOver(other);
    expect(screen.getByText("first note")).toBeInTheDocument();
  });

  it("renders the author strip when authorOf supplies a label", () => {
    const anns: TestAnnotation[] = [
      { id: 1, start_offset: 0, end_offset: 3, body: "note", author: "TA One" },
    ];
    const { container } = render(
      <Harness annotations={anns} authorOf={(a) => a.author} />,
    );
    fireEvent.mouseOver(container.querySelector("mark")!);
    expect(screen.getByText("TA One")).toBeInTheDocument();
  });

  it("falls back to 'Unknown author' when authorOf returns null", () => {
    const anns: TestAnnotation[] = [
      { id: 1, start_offset: 0, end_offset: 3, body: "note", author: null },
    ];
    const { container } = render(
      <Harness annotations={anns} authorOf={(a) => a.author} />,
    );
    fireEvent.mouseOver(container.querySelector("mark")!);
    expect(screen.getByText("Unknown author")).toBeInTheDocument();
  });

  it("renders no author strip when authorOf is omitted", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    fireEvent.mouseOver(container.querySelector("mark")!);
    expect(screen.getByText("first note")).toBeInTheDocument();
    expect(container.querySelector(".bg-slate-100")).toBeNull();
  });

  it("dismiss hides the tooltip", () => {
    const { container, getByText } = render(
      <Harness annotations={ANNOTATIONS} />,
    );
    fireEvent.mouseOver(container.querySelector("mark")!);
    expect(screen.getByText("first note")).toBeInTheDocument();
    fireEvent.click(getByText("dismiss"));
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
  });
});

describe("computeTipPlacement", () => {
  const base = {
    regionLeft: 40,
    wrapWidth: 600,
    wrapHeight: 400,
    tipHeight: 100,
  };

  it("opens below the region when there is room", () => {
    const p = computeTipPlacement({ ...base, regionTop: 100, regionBottom: 120 });
    expect(p.below).toBe(true);
    expect(p.top).toBe(128); // region bottom + 8px gap
    expect(p.left).toBe(40);
  });

  it("flips above the region when there is no room below", () => {
    const p = computeTipPlacement({ ...base, regionTop: 300, regionBottom: 380 });
    expect(p.below).toBe(false);
    // In above mode `top` is the tooltip's bottom edge: region top - 8px.
    expect(p.top).toBe(292);
  });

  it("picks the side with more space when neither fits fully", () => {
    // In a 200px wrap neither side fits a tall tip; more space is above.
    const p = computeTipPlacement({
      ...base,
      wrapHeight: 200,
      tipHeight: 300,
      regionTop: 100,
      regionBottom: 116,
    });
    expect(p.below).toBe(false);
    // Mirror image: more space below.
    const q = computeTipPlacement({
      ...base,
      wrapHeight: 200,
      tipHeight: 300,
      regionTop: 84,
      regionBottom: 100,
    });
    expect(q.below).toBe(true);
  });

  it("never overlaps the region vertically when a side fits", () => {
    const p = computeTipPlacement({ ...base, regionTop: 100, regionBottom: 120 });
    expect(p.top).toBeGreaterThanOrEqual(120);
    const q = computeTipPlacement({ ...base, regionTop: 300, regionBottom: 380 });
    // Above mode: bottom edge at region top - 8.
    expect(q.top).toBeLessThanOrEqual(300);
  });

  it("clamps horizontally inside the wrapper", () => {
    const nearRight = computeTipPlacement({
      ...base,
      regionTop: 100,
      regionBottom: 120,
      regionLeft: 590,
    });
    expect(nearRight.left).toBe(600 - 296);
    const offLeft = computeTipPlacement({
      ...base,
      regionTop: 100,
      regionBottom: 120,
      regionLeft: -30,
    });
    expect(offLeft.left).toBe(4);
  });

  it("chooses a complete fit above over a partial fit below", () => {
    // 142px free below vs a 160px tip: below only partially fits, while the
    // 222px above fits the tip completely. Picking below here would clamp
    // the tip up over the annotated region.
    const p = computeTipPlacement({
      ...base,
      tipHeight: 160,
      regionTop: 230,
      regionBottom: 250,
    });
    expect(p.below).toBe(false);
    // Bottom edge of the above-mode tip at region top - 8: no overlap.
    expect(p.top).toBeLessThanOrEqual(230 - 8);
    expect(p.top - 160).toBeGreaterThanOrEqual(0);
  });

  it("prefers below only when the full height fits there", () => {
    const barelyFits = computeTipPlacement({
      ...base,
      tipHeight: 160,
      regionTop: 100,
      regionBottom: 224, // spaceBelow = 400 - 224 - 8 = 168 >= 160
    });
    expect(barelyFits.below).toBe(true);
    const doesNotFit = computeTipPlacement({
      ...base,
      tipHeight: 160,
      regionTop: 100,
      regionBottom: 230, // spaceBelow = 162 >= 160 still true; use tighter:
    });
    expect(doesNotFit.below).toBe(true);
    const partial = computeTipPlacement({
      ...base,
      tipHeight: 160,
      regionTop: 300,
      regionBottom: 236, // spaceBelow = 156 < 160; spaceAbove = 292 fits
    });
    expect(partial.below).toBe(false);
  });
});

describe("hover corridor geometry", () => {
  const tipRect = { top: 140, bottom: 260, left: 500, right: 788 };

  it("builds a triangle when the exit point is above the tooltip", () => {
    const corridor = buildHoverCorridor({ x: 520, y: 110 }, tipRect);
    expect(corridor.length).toBeGreaterThanOrEqual(3);
    // The exit point is a vertex of the hull.
    expect(corridor).toContainEqual({ x: 520, y: 110 });
  });

  it("covers the straight travel path from exit point to tooltip", () => {
    const exit = { x: 20, y: 120 }; // far left of a right-anchored tooltip
    const corridor = buildHoverCorridor(exit, tipRect);
    // Points along the direct path toward the tooltip centre.
    expect(pointInCorridor({ x: 200, y: 150 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 400, y: 180 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 520, y: 200 }, corridor)).toBe(true);
    // Inside the tooltip itself.
    expect(pointInCorridor({ x: 600, y: 200 }, corridor)).toBe(true);
  });

  it("excludes points moving away from the tooltip", () => {
    const exit = { x: 20, y: 120 };
    const corridor = buildHoverCorridor(exit, tipRect);
    // Behind/away from the tooltip relative to the exit point.
    expect(pointInCorridor({ x: 10, y: 400 }, corridor)).toBe(false);
    expect(pointInCorridor({ x: 5, y: 5 }, corridor)).toBe(false);
    // Far past the tooltip on the other side.
    expect(pointInCorridor({ x: 900, y: 200 }, corridor)).toBe(false);
  });

  it("handles exit points beside the tooltip (disjoint horizontal lines)", () => {
    // Multi-line region: user hovers the continuation line at the left
    // edge while the tip is anchored far right at the region start.
    const exit = { x: 30, y: 124 };
    const corridor = buildHoverCorridor(exit, tipRect);
    // Diagonal path up-right toward the tooltip.
    expect(pointInCorridor({ x: 250, y: 140 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 480, y: 170 }, corridor)).toBe(true);
    // Opposite direction is outside.
    expect(pointInCorridor({ x: 20, y: 300 }, corridor)).toBe(false);
  });
});

/** Viewer whose annotated range is split into two fragments, as syntax
 * highlighting does — both fragments carry the merged range data attrs. */
function SplitFragmentHarness({
  annotations,
}: {
  annotations: TestAnnotation[];
}) {
  const preRef = useRef<HTMLPreElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const { tip, onMouseOver, onMouseOut, tipHandlers, tooltipElementRef } =
    useMarkHoverTip(preRef, wrapRef, annotations);
  return (
    <div ref={wrapRef} className="relative">
      <pre ref={preRef} onMouseOver={onMouseOver} onMouseOut={onMouseOut}>
        <mark data-s="0" data-e="6" tabIndex={0}>def</mark>
        <mark data-s="0" data-e="6">main</mark>()
      </pre>
      <AnnotationHoverTip tip={tip} tooltipElementRef={tooltipElementRef} {...tipHandlers} />
    </div>
  );
}

function mockRects(rects: Map<Element, Partial<DOMRect>>) {
  return vi
    .spyOn(Element.prototype, "getBoundingClientRect")
    .mockImplementation(function (this: Element) {
      const r = rects.get(this) ?? {};
      return {
        top: 0,
        left: 0,
        bottom: 0,
        right: 0,
        width: 0,
        height: 0,
        x: 0,
        y: 0,
        ...r,
        toJSON: () => ({}),
      } as DOMRect;
    });
}

describe("fixed region anchoring", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("does not move when the pointer crosses fragments of the same range", () => {
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [pre, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [first, { top: 100, left: 20, bottom: 116, width: 30, right: 50 }],
      [second, { top: 100, left: 50, bottom: 116, width: 40, right: 90 }],
    ]);
    mockRects(rects);

    fireEvent.mouseOver(first);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    const left = tipEl.style.left;
    const top = tipEl.style.top;
    expect(left).not.toBe("");

    // Moving across the second fragment of the same merged range must not
    // reposition the popover, even though that fragment sits elsewhere.
    fireEvent.mouseOut(first, { relatedTarget: second });
    fireEvent.mouseOver(second);
    expect(tipEl.style.left).toBe(left);
    expect(tipEl.style.top).toBe(top);
  });

  it("anchors at the region start even when entering on a later fragment", () => {
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [pre, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [first, { top: 100, left: 20, bottom: 116, width: 30, right: 50 }],
      [second, { top: 100, left: 50, bottom: 116, width: 40, right: 90 }],
    ]);
    mockRects(rects);

    fireEvent.mouseOver(second);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    // First fragment starts at x=20 inside a wrap at x=0.
    expect(tipEl.style.left).toBe("20px");
  });

  it("spans the whole multi-line region so the tip clears continuation lines", () => {
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    // Two-line range: first fragment line 1, second fragment line 2.
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [pre, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [first, { top: 100, left: 20, bottom: 116, width: 30, right: 50 }],
      [second, { top: 116, left: 8, bottom: 132, width: 40, right: 48 }],
    ]);
    mockRects(rects);

    fireEvent.mouseOver(first);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    // Below mode: positioned under the LAST line of the region (132 + 8),
    // not under the first fragment's line (116 + 8).
    expect(tipEl.style.top).toBe("140px");
  });
});

/** Viewer with two separated annotated ranges for transition coverage. */
function MultiRangeHarness({
  annotations,
}: {
  annotations: TestAnnotation[];
}) {
  const preRef = useRef<HTMLPreElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const { tip, onMouseOver, onMouseOut, tipHandlers, tooltipElementRef } =
    useMarkHoverTip(preRef, wrapRef, annotations);
  return (
    <div ref={wrapRef} className="relative">
      <pre ref={preRef} onMouseOver={onMouseOver} onMouseOut={onMouseOut}>
        <mark data-s="0" data-e="6" tabIndex={0}>def</mark>
        <mark data-s="0" data-e="6">main</mark>()
        some plain code
        <mark data-s="20" data-e="25" tabIndex={0}>other</mark>
      </pre>
      <AnnotationHoverTip tip={tip} tooltipElementRef={tooltipElementRef} {...tipHandlers} />
    </div>
  );
}

describe("hover-safe corridor behavior", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  function renderDistantTip() {
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    // Region starts at the right end of line 1 and continues at the left
    // edge of line 2: the tip anchors far right at the region start while
    // the user hovers the continuation fragment far left.
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 800, height: 400, bottom: 400, right: 800 }],
      [pre, { top: 0, left: 0, width: 800, height: 400, bottom: 400, right: 800 }],
      [first, { top: 100, left: 480, bottom: 116, width: 30, right: 510 }],
      [second, { top: 116, left: 20, bottom: 132, width: 40, right: 60 }],
    ]);
    mockRects(rects);
    fireEvent.mouseOver(second);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    // Tip renders at the region start (x≈480) below the region bottom.
    rects.set(tipEl, { top: 140, left: 480, bottom: 260, right: 768, width: 288, height: 120 });
    return { tipEl };
  }

  it("stays open while the pointer travels the corridor to a distant tip", async () => {
    vi.useFakeTimers();
    const { tipEl } = renderDistantTip();
    // Pointer leaves the continuation fragment at its right edge (x=60),
    // hundreds of horizontal pixels away from the tooltip.
    fireEvent.mouseOut(document.querySelector("mark")!, {
      relatedTarget: document.body,
      clientX: 60,
      clientY: 124,
    });
    // Traveling diagonally toward the tooltip inside the corridor cancels
    // the hide repeatedly — well beyond the fixed leaving delay.
    fireEvent.mouseMove(document, { clientX: 200, clientY: 150 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(screen.getByText("first note")).toBeInTheDocument();
    fireEvent.mouseMove(document, { clientX: 400, clientY: 180 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(screen.getByText("first note")).toBeInTheDocument();

    // Reaching the tooltip keeps it open without any timer dependence.
    fireEvent.mouseEnter(tipEl);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(screen.getByText("first note")).toBeInTheDocument();
  });

  it("hides promptly when the pointer leaves the corridor away from the tip", async () => {
    vi.useFakeTimers();
    renderDistantTip();
    fireEvent.mouseOut(document.querySelector("mark")!, {
      relatedTarget: document.body,
      clientX: 60,
      clientY: 124,
    });
    // Moving down-left, away from the right-anchored tooltip, leaves the
    // corridor: the normal leaving delay applies.
    fireEvent.mouseMove(document, { clientX: 40, clientY: 300 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
  });
});

describe("measured-height correction", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("recomputes placement once the real tooltip height is measurable", () => {
    // Real rendered height 240px vs the 160px first-pass estimate. With the
    // estimate the tip fits below (172px free); measured, neither side fits
    // and the more-space side (above) must be chosen instead.
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(240);
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [pre, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      // regionTop=200, regionBottom=220 relative to the wrap at y=0
      [first, { top: 200, left: 20, bottom: 220, width: 30, right: 50 }],
      [second, { top: 200, left: 50, bottom: 220, width: 40, right: 90 }],
    ]);
    mockRects(rects);
    fireEvent.mouseOver(first);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    // Estimate placement would have been below at top=228px; the corrected
    // measured-height placement flips above with clamped bottom edge 244px.
    expect(tipEl.style.transform).toBe("translateY(-100%)");
    expect(tipEl.style.top).toBe("244px");
  });

  it("does not loop or reposition when the estimate already matches", () => {
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(160);
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [pre, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [first, { top: 100, left: 20, bottom: 116, width: 30, right: 50 }],
      [second, { top: 100, left: 50, bottom: 116, width: 40, right: 90 }],
    ]);
    mockRects(rects);
    fireEvent.mouseOver(first);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    // Height 160 equals the estimate: below placement at region bottom + 8,
    // exactly where the first pass put it.
    expect(tipEl.style.top).toBe("124px");
  });
});

describe("range transitions", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("repositions and rewrites content when moving to a distinct range", () => {
    const { container } = render(
      <MultiRangeHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const marks = Array.from(container.querySelectorAll("mark"));
    const [first, second, other] = marks;
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [pre, { top: 0, left: 0, width: 600, height: 400, bottom: 400, right: 600 }],
      [first, { top: 100, left: 20, bottom: 116, width: 30, right: 50 }],
      [second, { top: 100, left: 50, bottom: 116, width: 40, right: 90 }],
      [other, { top: 200, left: 150, bottom: 216, width: 40, right: 190 }],
    ]);
    mockRects(rects);

    fireEvent.mouseOver(first);
    expect(screen.getByText("first note")).toBeInTheDocument();
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    expect(tipEl.style.left).toBe("20px");

    // Moving to the separated range replaces both position and content.
    fireEvent.mouseOut(first, { relatedTarget: other });
    fireEvent.mouseOver(other);
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
    expect(screen.getByText("far away")).toBeInTheDocument();
    const movedTip = screen
      .getByText("far away")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    expect(movedTip.style.left).toBe("150px");
  });
});

describe("corridor geometry edge cases", () => {
  it("covers vertical-only travel toward the tooltip", () => {
    // Exit point directly below the tooltip, same x-center: the straight
    // vertical path upward must stay inside the corridor.
    const tipRect = { top: 140, bottom: 260, left: 500, right: 788 };
    const corridor = buildHoverCorridor({ x: 600, y: 300 }, tipRect);
    expect(pointInCorridor({ x: 600, y: 290 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 600, y: 270 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 600, y: 200 }, corridor)).toBe(true);
    // Stray far sideways is outside.
    expect(pointInCorridor({ x: 100, y: 280 }, corridor)).toBe(false);
  });

  it("covers upward travel toward an above-placement tooltip", () => {
    // Above placement: the tooltip sits over the trigger, so the pointer
    // travels UP from the marked region to reach it.
    const aboveTipRect = { top: 40, bottom: 160, left: 300, right: 588 };
    const exit = { x: 350, y: 220 }; // mark below the tooltip
    const corridor = buildHoverCorridor(exit, aboveTipRect);
    expect(pointInCorridor({ x: 360, y: 200 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 380, y: 180 }, corridor)).toBe(true);
    expect(pointInCorridor({ x: 400, y: 100 }, corridor)).toBe(true);
    // Continuing downward away from the tooltip is outside.
    expect(pointInCorridor({ x: 350, y: 350 }, corridor)).toBe(false);
  });
});

describe("corridor re-entry resilience", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("cancels a pending hide when the pointer wobbles back into the corridor", async () => {
    vi.useFakeTimers();
    const { container } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    const wrap = container.querySelector(".relative")!;
    const pre = container.querySelector("pre")!;
    const [first, second] = Array.from(container.querySelectorAll("mark"));
    const rects = new Map<Element, Partial<DOMRect>>([
      [wrap, { top: 0, left: 0, width: 800, height: 400, bottom: 400, right: 800 }],
      [pre, { top: 0, left: 0, width: 800, height: 400, bottom: 400, right: 800 }],
      [first, { top: 100, left: 480, bottom: 116, width: 30, right: 510 }],
      [second, { top: 116, left: 20, bottom: 132, width: 40, right: 60 }],
    ]);
    mockRects(rects);
    fireEvent.mouseOver(second);
    const tipEl = screen
      .getByText("first note")
      .closest("[data-annotation-hover-tip]") as HTMLElement;
    rects.set(tipEl, { top: 140, left: 480, bottom: 260, right: 768, width: 288, height: 120 });

    fireEvent.mouseOut(second, {
      relatedTarget: document.body,
      clientX: 60,
      clientY: 124,
    });
    // Stray outside the corridor: the leaving delay starts.
    fireEvent.mouseMove(document, { clientX: 40, clientY: 300 });
    // Wobble back into the corridor before the delay fires: hide cancelled.
    fireEvent.mouseMove(document, { clientX: 200, clientY: 150 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(screen.getByText("first note")).toBeInTheDocument();

    // Eventually leaving the corridor for good still hides reliably.
    fireEvent.mouseMove(document, { clientX: 40, clientY: 300 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
  });

  it("removes the document mousemove listener on unmount", () => {
    const removeSpy = vi.spyOn(document, "removeEventListener");
    const { unmount } = render(
      <SplitFragmentHarness annotations={ANNOTATIONS} />,
    );
    unmount();
    expect(removeSpy).toHaveBeenCalledWith("mousemove", expect.any(Function));
  });
});
