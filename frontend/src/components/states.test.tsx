import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { InlineError, InlineLoading, InlineWarning } from "./states";

describe("inline state primitives", () => {
  it("renders inline errors as alerts", () => {
    render(<InlineError>Save failed</InlineError>);

    expect(screen.getByRole("alert")).toHaveTextContent("Save failed");
  });

  it("supports compact and panel variants", () => {
    render(
      <InlineError size="xs" panel>
        Export failed
      </InlineError>,
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveClass("text-xs", "border-red-200", "bg-red-50");
  });

  it("renders warning alerts with the same alert semantics", () => {
    render(<InlineWarning>Sync is stale</InlineWarning>);

    expect(screen.getByRole("alert")).toHaveTextContent("Sync is stale");
  });

  it("renders compact loading without live-region semantics by default", () => {
    render(<InlineLoading size="xs" label="Loading attempts…" />);

    const loading = screen.getByText("Loading attempts…");
    expect(loading).not.toHaveAttribute("role");
    expect(loading).toHaveClass("text-xs");
    expect(loading).not.toHaveClass("text-sm");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("supports standalone block loading copy", () => {
    render(<InlineLoading as="p" label="Loading questions…" />);

    const loading = screen.getByText("Loading questions…");
    expect(loading.tagName).toBe("P");
    expect(loading).not.toHaveAttribute("role");
  });
});
