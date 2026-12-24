import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AnnotationHoverTip,
  computeTipPlacement,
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
      <AnnotationHoverTip tip={tip} authorOf={authorOf} {...tipHandlers} />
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
  const { tip, onMouseOver, onMouseOut, tipHandlers } = useMarkHoverTip(
    preRef,
    wrapRef,
    annotations,
  );
  return (
    <div ref={wrapRef} className="relative">
      <pre ref={preRef} onMouseOver={onMouseOver} onMouseOut={onMouseOut}>
        <mark data-s="0" data-e="6" tabIndex={0}>def</mark>
        <mark data-s="0" data-e="6">main</mark>()
      </pre>
      <AnnotationHoverTip tip={tip} {...tipHandlers} />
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
