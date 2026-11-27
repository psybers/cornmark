import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MarkdownField } from "./MarkdownField";

describe("MarkdownField", () => {
  it("edits the markdown source and calls onChange", () => {
    const onChange = vi.fn();
    render(<MarkdownField id="f" value="hello" onChange={onChange} />);
    const ta = document.getElementById("f") as HTMLTextAreaElement;
    fireEvent.change(ta, { target: { value: "hello **world**" } });
    expect(onChange).toHaveBeenCalledWith("hello **world**");
  });

  it("wraps the selection with a toolbar tool", () => {
    const onChange = vi.fn();
    render(<MarkdownField id="f" value="plain" onChange={onChange} />);
    const ta = document.getElementById("f") as HTMLTextAreaElement;
    ta.setSelectionRange(0, 5);
    fireEvent.click(screen.getByTitle("Bold"));
    expect(onChange).toHaveBeenCalledWith("**plain**");
  });

  it("toggles to a rendered markdown preview", () => {
    const { container } = render(
      <MarkdownField id="f" value="# Title\n\nSome `code`." onChange={() => {}} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(container.querySelector("h1")?.textContent).toContain("Title");
    expect(container.querySelector("code")?.textContent).toBe("code");
    expect(document.getElementById("f")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Write" }));
    expect(document.getElementById("f")).toBeInTheDocument();
  });
});
