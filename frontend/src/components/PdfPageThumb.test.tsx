import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PdfPageThumb } from "./PdfPageThumb";

describe("PdfPageThumb", () => {
  it("renders a focusable button that opens the viewer on click", async () => {
    const onOpen = vi.fn();
    const user = userEvent.setup();
    const { container } = render(
      <PdfPageThumb
        src="/thumb.png"
        label="Packet 1 page 2"
        onOpen={onOpen}
        imgClassName="h-20"
      />,
    );

    const button = screen.getByRole("button", {
      name: "View Packet 1 page 2 in PDF viewer",
    });
    // Keyboard-focusable by default (native button).
    button.focus();
    expect(button).toHaveFocus();

    await user.click(button);
    expect(onOpen).toHaveBeenCalledTimes(1);
    // alt="" keeps the image decorative inside the labelled button.
    expect(container.querySelector("img")).toHaveAttribute("src", "/thumb.png");
  });
});
