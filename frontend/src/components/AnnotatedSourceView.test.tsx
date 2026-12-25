import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AnnotatedSourceView } from "./AnnotatedSourceView";

describe("AnnotatedSourceView annotation keyboard exposure", () => {
  it("uses the merged range so one keyboard stop exposes every overlapping annotation", async () => {
    const { container } = render(
      <AnnotatedSourceView
        filePath="solution.py"
        text="abcdefgh"
        ranges={[
          [0, 5],
          [3, 8],
        ]}
        annotations={[
          { id: 1, start_offset: 0, end_offset: 5, body: "first overlapping note" },
          { id: 2, start_offset: 3, end_offset: 8, body: "second overlapping note" },
        ]}
      />,
    );

    await waitFor(() => {
      expect(container.querySelector("mark[tabindex='0']")).not.toBeNull();
    });
    const marks = [...container.querySelectorAll("mark")];
    const focusable = marks.filter((mark) => mark.getAttribute("tabindex") === "0");
    expect(focusable).toHaveLength(1);
    // The first render fragment is tiny, but its tooltip range is the complete
    // merged overlap rather than that fragment's own offsets.
    expect(focusable[0]).toHaveAttribute("data-s", "0");
    expect(focusable[0]).toHaveAttribute("data-e", "8");

    fireEvent.focus(focusable[0]);
    expect(screen.getByText("first overlapping note")).toBeInTheDocument();
    expect(screen.getByText("second overlapping note")).toBeInTheDocument();

    // Browser focus scrolling must not immediately dismiss keyboard-triggered
    // annotation content. Escape remains the explicit dismissal mechanism.
    const pre = container.querySelector("pre")!;
    fireEvent.scroll(pre);
    expect(screen.getByText("first overlapping note")).toBeInTheDocument();
    expect(screen.getByText("second overlapping note")).toBeInTheDocument();
    fireEvent.keyDown(pre, { key: "Escape" });
    expect(screen.queryByText("first overlapping note")).not.toBeInTheDocument();
    expect(screen.queryByText("second overlapping note")).not.toBeInTheDocument();
  });

  it("uses the contrast-audited viewer and annotation-range colors", async () => {
    const { container, rerender } = render(
      <AnnotatedSourceView filePath="solution.py" text="def f(): pass" ranges={[[0, 3]]} />,
    );
    await waitFor(() => {
      expect(container.querySelector(".token.keyword")).not.toBeNull();
    });

    const viewer = container.querySelector(".source-viewer")!;
    expect(viewer).toHaveClass("bg-slate-50");
    expect(viewer).toHaveClass("text-xs");
    expect(container.querySelector("mark")).toHaveClass("bg-amber-200");

    rerender(
      <AnnotatedSourceView
        filePath="solution.py"
        text="def f(): pass"
        ranges={[[0, 3]]}
        selectedRange={[0, 3]}
      />,
    );
    expect(container.querySelector("mark")).toHaveClass("selected-annotation");
    expect(container.querySelector("mark")).toHaveClass("bg-violet-300");
  });

  it("keeps a keyboard stop when the annotated range starts on a newline", async () => {
    const { container } = render(
      <AnnotatedSourceView
        filePath="solution.py"
        text={"abc\ndef"}
        ranges={[[3, 7]]}
        annotations={[
          { id: 1, start_offset: 3, end_offset: 7, body: "newline-spanning note" },
        ]}
      />,
    );

    await waitFor(() => {
      expect(container.querySelector("mark[tabindex='0']")).not.toBeNull();
    });
    const mark = container.querySelector("mark[tabindex='0']")!;
    expect(mark.textContent).toBe("def");
    fireEvent.focus(mark);
    expect(screen.getByText("newline-spanning note")).toBeInTheDocument();
  });
});
