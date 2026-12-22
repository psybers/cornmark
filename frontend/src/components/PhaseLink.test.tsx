import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { PhaseLink } from "./PhaseLink";

function renderLink(ui: React.ReactElement) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

describe("PhaseLink", () => {
  it("renders an enabled link", () => {
    renderLink(<PhaseLink to="/x">Outline</PhaseLink>);
    expect(screen.getByRole("link", { name: "Outline" })).toHaveAttribute(
      "href",
      "/x",
    );
  });

  it("renders the disabled reason as persistent visible text, not a tooltip", () => {
    renderLink(
      <PhaseLink to="/x" enabled={false} hint="Set up the outline first">
        Grading
      </PhaseLink>,
    );
    // The reason is part of readable page content: keyboard, touch, pointer,
    // and screen-reader users all encounter it without any interaction.
    expect(screen.getByText("(Set up the outline first)")).toBeInTheDocument();
    const disabled = screen.getByText("Grading");
    expect(disabled).toHaveAttribute("aria-disabled", "true");
    // No information may be locked behind a `title` tooltip.
    expect(disabled).not.toHaveAttribute("title");
    expect(disabled.closest("[title]")).toBeNull();
  });

  it("renders no hint markup when enabled", () => {
    renderLink(
      <PhaseLink to="/x" hint="Set up the outline first">
        Grading
      </PhaseLink>,
    );
    expect(screen.queryByText(/Set up the outline first/)).not.toBeInTheDocument();
  });
});
