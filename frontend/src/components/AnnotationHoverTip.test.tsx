import { fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { describe, expect, it } from "vitest";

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
  const { tip, onMouseOver, onMouseOut, dismiss } = useMarkHoverTip(
    preRef,
    wrapRef,
    annotations,
  );
  return (
    <div ref={wrapRef} className="relative">
      <pre ref={preRef} onMouseOver={onMouseOver} onMouseOut={onMouseOut}>
        <mark data-s="0" data-e="3">def</mark>main():
      </pre>
      <AnnotationHoverTip tip={tip} authorOf={authorOf} />
      <button type="button" onClick={dismiss}>
        dismiss
      </button>
    </div>
  );
}

describe("useMarkHoverTip + AnnotationHoverTip", () => {
  it("shows bodies of annotations overlapping the hovered mark", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    fireEvent.mouseOver(container.querySelector("mark")!);
    expect(screen.getByText("first note")).toBeInTheDocument();
    expect(screen.getByText("second note")).toBeInTheDocument();
    expect(screen.queryByText("far away")).not.toBeInTheDocument();
  });

  it("hides when the pointer leaves marked regions", () => {
    const { container } = render(<Harness annotations={ANNOTATIONS} />);
    const mark = container.querySelector("mark")!;
    fireEvent.mouseOver(mark);
    expect(screen.getByText("first note")).toBeInTheDocument();
    fireEvent.mouseOut(mark, { relatedTarget: document.body });
    expect(screen.queryByText("first note")).not.toBeInTheDocument();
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
