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


  it("shows the form-save keyboard hint while writing and hides it in preview", () => {
    render(<MarkdownField id="f" value="hello" onChange={() => {}} />);
    expect(
      screen.getByText("Press Enter for a new line. Save the surrounding form to apply changes."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(
      screen.queryByText("Press Enter for a new line. Save the surrounding form to apply changes."),
    ).not.toBeInTheDocument();
  });

  it("uses autosave copy for autosaved answer fields", () => {
    render(
      <MarkdownField id="f" value="hello" onChange={() => {}} saveBehavior="autosave" />,
    );
    expect(
      screen.getByText("Press Enter for a new line. Answers save automatically as you type."),
    ).toBeInTheDocument();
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
