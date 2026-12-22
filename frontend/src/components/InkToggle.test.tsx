import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { InkToggle } from "./InkToggle";

describe("InkToggle", () => {
  it("reflects the current variant and toggles on click", () => {
    const onChange = vi.fn();
    const { rerender } = render(<InkToggle value="" onChange={onChange} />);
    const btn = screen.getByRole("switch", { name: /ink/i });
    expect(btn).toHaveAttribute("aria-checked", "false");
    expect(btn).toHaveTextContent("original");
    expect(screen.getByText("Enhanced ink is tinted dark red.")).toBeInTheDocument();

    fireEvent.click(btn);
    expect(onChange).toHaveBeenCalledWith("enhance");

    rerender(<InkToggle value="enhance" onChange={onChange} />);
    expect(btn).toHaveAttribute("aria-checked", "true");
    expect(btn).toHaveTextContent("enhanced");
    fireEvent.click(btn);
    expect(onChange).toHaveBeenCalledWith("");
  });
});
