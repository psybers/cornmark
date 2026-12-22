import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AnnotationHoverTip,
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
