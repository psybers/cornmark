import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { InlineDisclosure } from "./InlineDisclosure";

describe("InlineDisclosure", () => {
  it("uses native details/summary so supplemental content is keyboard and touch operable", () => {
    render(
      <InlineDisclosure summary="Technical details">
        full diagnostic value
      </InlineDisclosure>,
    );

    const summary = screen.getByText("Technical details");
    const details = summary.closest("details");
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute("open");

    // jsdom does not implement the browser's native summary activation
    // behavior; the semantic contract is the element choice itself. Native
    // details/summary is focusable and toggles with click, touch, Enter, and
    // Space in browsers without a hover-only tooltip or custom key handler.
    expect(summary.tagName).toBe("SUMMARY");
    summary.focus();
    expect(summary).toHaveFocus();
    expect(screen.getByText("full diagnostic value")).toBeInTheDocument();
  });
});
