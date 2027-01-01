import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AvailableGlyph, CurrentGlyph } from "./StepStateIcons";

describe("workflow state glyphs", () => {
  it("renders the current glyph as a blue filled circle with a white right arrow", () => {
    const { container } = render(<CurrentGlyph />);
    const svg = container.querySelector("svg");
    expect(svg).toHaveClass("text-blue-600");
    expect(svg?.querySelector("circle")).toHaveAttribute("fill", "currentColor");
    expect(svg?.querySelector("path")).toHaveAttribute("stroke", "#fff");
  });

  it("renders the available glyph as an unfilled blue circle with a blue right arrow", () => {
    const { container } = render(<AvailableGlyph />);
    const svg = container.querySelector("svg");
    expect(svg).toHaveClass("text-blue-600");
    expect(svg?.querySelector("circle")).toHaveAttribute("fill", "none");
    expect(svg?.querySelector("circle")).toHaveAttribute("stroke", "currentColor");
    expect(svg?.querySelector("path")).toHaveAttribute("stroke", "currentColor");
  });
});
