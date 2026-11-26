import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FilePicker } from "./FilePicker";

describe("FilePicker", () => {
  it("renders a button-styled picker and reports the chosen file", () => {
    const onChange = vi.fn();
    render(<FilePicker ariaLabel="Pick a PDF" onChange={onChange} />);

    const input = screen.getByLabelText("Pick a PDF");
    expect(input).toHaveAttribute("type", "file");

    const file = new File(["%PDF"], "scan.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [file] } });
    expect(onChange).toHaveBeenCalledWith([file]);
  });

  it("reports every chosen file in multiple mode", () => {
    const onChange = vi.fn();
    render(<FilePicker ariaLabel="Pick files" multiple onChange={onChange} />);

    const input = screen.getByLabelText("Pick files");
    expect(input).toHaveAttribute("multiple");

    const files = [
      new File(["a"], "main.py"),
      new File(["b"], "util.py"),
    ];
    fireEvent.change(input, { target: { files } });
    expect(onChange).toHaveBeenCalledWith(files);
  });

  it("shows the selected file name when provided", () => {
    render(<FilePicker fileName="batch-1.pdf" onChange={vi.fn()} />);
    expect(screen.getByText("batch-1.pdf")).toBeInTheDocument();
  });

  it("renders a disabled affordance without an interactive input", () => {
    render(<FilePicker disabled onChange={vi.fn()} label="Choose file" />);
    expect(screen.getByLabelText("Choose file")).toBeDisabled();
    expect(screen.getByText("Choose file")).toBeInTheDocument();
  });
});
