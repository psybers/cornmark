import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CurrentGlyph } from "./StepStateIcons";

describe("CurrentGlyph", () => {
  it("renders a blue circle with a white right arrow", () => {
    const { container } = render(<CurrentGlyph />);
    const svg = container.querySelector("svg");

    expect(svg).toHaveClass("text-blue-600");
    expect(svg?.querySelector("circle")).toHaveAttribute("fill", "currentColor");
    expect(svg?.querySelector("circle")).toHaveAttribute("r", "8");
    expect(svg?.querySelector("path")).toHaveAttribute(
      "d",
      "M4.75 8h5.5M8.2 4.9L11.25 8l-3.05 3.1",
    );
    expect(svg?.querySelector("path")).toHaveAttribute("stroke", "#fff");
  });
});
