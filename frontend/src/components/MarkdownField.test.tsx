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
    fireEvent.click(screen.getByRole("button", { name: "Bold" }));
    expect(onChange).toHaveBeenCalledWith("**plain**");
  });

  it("gives terse toolbar controls explicit accessible names", () => {
    render(<MarkdownField id="f" value="hello" onChange={() => {}} />);

    // WCAG 2.5.3 label-in-name: names start with the visible alphanumeric
    // label where the terse label is not already part of the descriptive
    // title; glyph-only labels keep the descriptive title alone.
    for (const [name, visible] of [
      ["Bold", "B"],
      ["Italic", "I"],
      ["Inline code", "</>"],
      ["Code block", "{ }"],
      ["H1 — Heading 1", "H1"],
      ["H2 — Heading 2", "H2"],
      ["H3 — Heading 3", "H3"],
      ["Link", "link"],
      ["Bulleted list", "•"],
      ["1. — Numbered list", "1."],
      ["Horizontal rule", "---"],
    ] as const) {
      expect(screen.getByRole("button", { name })).toHaveTextContent(visible);
    }
  });

  it("supports a persistent external visible label", () => {
    render(
      <>
        <label htmlFor="f">Project description</label>
        <MarkdownField
          id="f"
          value="hello"
          placeholder="Write project details"
          onChange={() => {}}
        />
      </>,
    );

    expect(screen.getByRole("textbox", { name: "Project description" })).toBeInTheDocument();
  });

  it("supports labelling by visible question context", () => {
    render(
      <>
        <h3 id="question-title">Explain diffusion</h3>
        <MarkdownField
          id="f"
          ariaLabelledby="question-title"
          value="hello"
          onChange={() => {}}
        />
      </>,
    );

    expect(screen.getByRole("textbox", { name: "Explain diffusion" })).toBeInTheDocument();
  });

  it("connects the visible keyboard hint as part of the field description", () => {
    render(<MarkdownField id="f" value="hello" onChange={() => {}} />);

    const field = document.getElementById("f") as HTMLTextAreaElement;
    expect(field).toHaveAttribute("aria-describedby", "f-markdown-hint");
    expect(field).toHaveAccessibleDescription(
      "Press Enter for a new line. Save the surrounding form to apply changes.",
    );
  });

  it("preserves caller-provided descriptions alongside the keyboard hint", () => {
    render(
      <>
        <p id="question-body">Use complete sentences.</p>
        <p id="f-error">Enter an answer.</p>
        <MarkdownField
          id="f"
          ariaDescribedby="question-body f-error"
          value="hello"
          onChange={() => {}}
        />
      </>,
    );

    expect(document.getElementById("f")).toHaveAttribute(
      "aria-describedby",
      "question-body f-error f-markdown-hint",
    );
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
