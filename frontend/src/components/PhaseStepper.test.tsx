import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { PhaseStepper } from "./PhaseStepper";

function renderStepper(ui: React.ReactElement) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

describe("PhaseStepper", () => {
  it("renders available phases as links in an ordered list", () => {
    renderStepper(
      <PhaseStepper
        steps={[
          { label: "Outline", to: "/outline" },
          { label: "Grading", to: "/grading" },
        ]}
      />,
    );
    const list = screen.getByRole("list", { name: "Workflow phases" });
    expect(list).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Outline" })).toHaveAttribute(
      "href",
      "/outline",
    );
    expect(screen.getByRole("link", { name: "Grading" })).toHaveAttribute(
      "href",
      "/grading",
    );
  });

  it("marks completed and current phases with shared glyphs and accessible state text", () => {
    renderStepper(
      <PhaseStepper
        steps={[
          { label: "Outline", to: "/outline", done: true },
          { label: "Grading", to: "/grading", done: false },
          { label: "Submissions", to: "/submissions" },
        ]}
      />,
    );

    const completed = screen.getByRole("link", { name: "Outline (completed)" });
    expect(completed.querySelector("svg")).toHaveClass("text-emerald-600");
    const current = screen.getByRole("link", { name: "Grading (current step)" });
    expect(current.querySelector("svg")).toHaveClass("text-blue-600");
    // Steps without a server completion signal remain plain available links.
    expect(screen.getByRole("link", { name: "Submissions" })).toBeInTheDocument();
  });

  it("marks an available incomplete phase without making it the current step", () => {
    renderStepper(
      <PhaseStepper
        steps={[
          { label: "Grading", to: "/grading", done: false },
          { label: "Review", to: "/review", done: false, current: false },
        ]}
      />,
    );

    expect(screen.getByRole("link", { name: "Grading (current step)" })).toBeInTheDocument();
    const review = screen.getByRole("link", { name: "Review (available)" });
    expect(review).toHaveAttribute("href", "/review");
    expect(review.querySelector("circle")).toHaveAttribute("fill", "none");
    expect(review.querySelector("circle")).toHaveAttribute("stroke", "currentColor");
  });

  it("shows only the first unavailable phase's hint as persistent visible text", () => {
    renderStepper(
      <PhaseStepper
        steps={[
          { label: "Outline", to: "/outline" },
          { label: "Matches", to: "/matches", enabled: false, hint: "Upload and split a scan batch" },
          { label: "Grading", to: "/grading", enabled: false, hint: "Confirm at least one packet match" },
        ]}
      />,
    );
    // The blocker's remediation is persistent visible page content, not a
    // tooltip (A11Y-25): keyboard, touch, and screen-reader users all
    // encounter it without any interaction.
    expect(screen.getByText("Upload and split a scan batch")).toBeInTheDocument();
    // Later phases are locked transitively behind the blocker, so their
    // hints are not rendered as separate visible noise.
    expect(
      screen.queryByText("Confirm at least one packet match"),
    ).not.toBeInTheDocument();
  });

  it("marks locked phases disabled without tooltips and gives screen readers the reason", () => {
    renderStepper(
      <PhaseStepper
        steps={[
          { label: "Matches", to: "/matches", enabled: false, hint: "Upload and split a scan batch" },
          { label: "Grading", to: "/grading", enabled: false, hint: "Confirm a packet match" },
        ]}
      />,
    );
    const blocker = screen.getByText("Matches", { exact: true }).closest("span")!;
    expect(blocker).toHaveAttribute("aria-disabled", "true");
    expect(blocker).not.toHaveAttribute("title");
    expect(blocker.closest("[title]")).toBeNull();
    // The blocker carries its specific reason in its accessible text…
    expect(
      screen.getByText("(locked: Upload and split a scan batch)"),
    ).toBeInTheDocument();
    // …and transitively locked phases explain the dependency.
    expect(
      screen.getAllByText("(locked: complete the earlier phases first)").length,
    ).toBeGreaterThan(0);
  });

  it("renders no hint markup when every phase is available", () => {
    renderStepper(
      <PhaseStepper
        steps={[{ label: "Grading", to: "/grading", hint: "Set up the outline" }]}
      />,
    );
    expect(screen.queryByText(/Set up the outline/)).not.toBeInTheDocument();
  });
});
