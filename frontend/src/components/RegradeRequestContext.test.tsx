import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RegradeRequestContext } from "./RegradeRequestContext";

describe("RegradeRequestContext", () => {
  it("marks long unbroken dispute and resolution text as wrappable", () => {
    const unbroken = `dispute${"x".repeat(150)}`;
    const { container } = render(
      <RegradeRequestContext
        request={{
          id: 1,
          status: "open",
          reason: unbroken,
          resolution_note: unbroken,
          student_label: "Alex Doe",
          created_at: "2026-01-02T12:00:00Z",
          resolved_at: null,
        }}
        itemLabel="Question"
        timeZone="UTC"
      />,
    );

    expect(screen.getAllByText(unbroken)).toHaveLength(2);
    const wrapped = container.querySelectorAll("p.whitespace-pre-wrap");
    expect(wrapped).toHaveLength(2);
    for (const text of wrapped) {
      expect(text.className).toContain("[overflow-wrap:anywhere]");
    }
  });
});
