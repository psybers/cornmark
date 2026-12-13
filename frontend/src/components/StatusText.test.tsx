import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatusText } from "./StatusText";

describe("StatusText", () => {
  it("renders polite tone as a status live region", () => {
    render(<StatusText>Saved</StatusText>);
    const el = screen.getByRole("status");
    expect(el).toHaveTextContent("Saved");
    expect(el.tagName).toBe("P");
  });

  it("renders assertive tone as an alert", () => {
    render(<StatusText tone="assertive">Save failed</StatusText>);
    expect(screen.getByRole("alert")).toHaveTextContent("Save failed");
  });

  it("supports inline span rendering for use inside paragraphs", () => {
    render(
      <p>
        before <StatusText as="span">Syncing…</StatusText> after
      </p>,
    );
    const el = screen.getByRole("status");
    expect(el.tagName).toBe("SPAN");
  });

  it("passes through id and className so aria-describedby wiring stays intact", () => {
    render(
      <StatusText id="upload-error" className="text-red-700">
        Upload failed
      </StatusText>,
    );
    const el = screen.getByRole("status");
    expect(el).toHaveAttribute("id", "upload-error");
    expect(el).toHaveClass("text-red-700");
  });
});
