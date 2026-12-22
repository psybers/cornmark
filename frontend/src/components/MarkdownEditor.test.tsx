import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { MarkdownEditor } from "./MarkdownEditor";

function renderEditor(overrides: Partial<Parameters<typeof MarkdownEditor>[0]> = {}) {
  const props = {
    boxRef: createRef<HTMLDivElement>(),
    anchor: { left: 0, top: 0, above: false },
    title: "Annotating line 1",
    value: "",
    onChange: vi.fn(),
    busy: false,
    submitLabel: "Add annotation",
    onSubmit: vi.fn(),
    onCancel: vi.fn(),
    ...overrides,
  };
  render(<MarkdownEditor {...props} />);
  return props;
}

const ta = () =>
  screen.getByRole("textbox", { name: "Annotation comment" }) as HTMLTextAreaElement;

describe("MarkdownEditor", () => {
  it("uses the visible annotation context as the dialog name and labels editing controls", () => {
    renderEditor({ value: "existing body", sourceContext: "def main():" });
    const dialog = screen.getByRole("dialog", { name: "Annotating line 1" });
    expect(dialog).toBeInTheDocument();
    const descriptionId = dialog.getAttribute("aria-describedby");
    expect(descriptionId).toBeTruthy();
    expect(document.getElementById(descriptionId!)).toHaveTextContent(
      "Selected source excerpt: def main():",
    );
    expect(ta()).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bold" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Italic" })).toBeInTheDocument();
  });

  it("focuses the textarea with the caret at char 0 on open", () => {
    renderEditor({ value: "existing body" });
    expect(ta()).toHaveFocus();
    expect(ta().selectionStart).toBe(0);
    expect(ta().selectionEnd).toBe(0);
  });

  it("submits on Enter and cancels on Escape or the close button", async () => {
    const props = renderEditor({ value: "a comment" });
    expect(
      screen.getByText("Press Enter to save, or Shift+Enter for a new line. Escape cancels."),
    ).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(props.onSubmit).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(ta(), { key: "Escape" });
    expect(props.onCancel).toHaveBeenCalledTimes(1);

    await userEvent.click(
      screen.getByRole("button", { name: "Cancel annotation" }),
    );
    expect(props.onCancel).toHaveBeenCalledTimes(2);
  });

  it("keeps the compact submit button dimensions (px-3 py-1.5 text-xs)", () => {
    renderEditor({ value: "a comment" });
    const submit = screen.getByRole("button", { name: "Add annotation" });
    expect(submit).toHaveClass("px-3", "py-1.5", "text-xs");
    expect(submit).not.toHaveClass("px-2", "py-0.5");
  });

  it("uses a wrapping narrow-viewport layout constrained to its container", () => {
    renderEditor({ value: "a comment" });
    const dialog = screen.getByRole("dialog", { name: "Annotating line 1" });
    expect(dialog).toHaveClass("max-w-[calc(100%-0.5rem)]");
    expect(ta()).toHaveClass("min-w-0", "flex-[1_1_12rem]");
    expect(ta().parentElement).toHaveClass("flex-wrap");
  });

  it("does not submit on Shift+Enter", () => {
    const props = renderEditor({ value: "a comment" });
    fireEvent.keyDown(ta(), { key: "Enter", shiftKey: true });
    expect(props.onSubmit).not.toHaveBeenCalled();
  });

  it("does not submit an empty comment", async () => {
    const props = renderEditor({ value: "   " });
    const add = screen.getByRole("button", { name: "Add annotation" });
    expect(add).toBeDisabled();
    await userEvent.keyboard("{Enter}");
    expect(props.onSubmit).not.toHaveBeenCalled();
  });

  it("toggles a rendered Markdown preview", async () => {
    renderEditor({ value: "**bold** comment" });
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));

    expect(
      screen.queryByPlaceholderText("Annotation comment"),
    ).not.toBeInTheDocument();
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    expect(screen.getByTitle("Bold")).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: "Write" }));
    expect(ta()).toBeInTheDocument();
    expect(screen.getByTitle("Bold")).toBeEnabled();
  });

  it("inserts Markdown markers around the selection via the toolbar", async () => {
    function Harness() {
      const [value, setValue] = useState("hello world");
      return (
        <MarkdownEditor
          boxRef={createRef<HTMLDivElement>()}
          anchor={{ left: 0, top: 0, above: false }}
          title="t"
          value={value}
          onChange={setValue}
          busy={false}
          submitLabel="Add"
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
        />
      );
    }
    render(<Harness />);
    const input = ta();
    input.setSelectionRange(0, 5);
    await userEvent.click(screen.getByTitle("Bold"));
    // The wrapped selection is restored after the toolbar click.
    await vi.waitFor(() => {
      expect(input).toHaveValue("**hello** world");
      expect(input.selectionStart).toBe(2);
      expect(input.selectionEnd).toBe(7);
    });
  });
});
