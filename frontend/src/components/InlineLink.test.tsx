import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { InlineLink, InlineRouterLink } from "./InlineLink";

describe("InlineLink", () => {
  it("applies the permanent-underline inline-link styling", () => {
    render(<InlineLink href="/x">read more</InlineLink>);
    const link = screen.getByRole("link", { name: "read more" });
    expect(link).toHaveClass("text-sky-700", "underline", "underline-offset-2");
    expect(link).toHaveAttribute("href", "/x");
  });

  it("merges additional classes without dropping the base styling", () => {
    render(
      <InlineLink href="/x" className="text-xs">
        small
      </InlineLink>,
    );
    const link = screen.getByRole("link", { name: "small" });
    expect(link).toHaveClass("text-xs", "underline");
  });

  it("allows intentional overrides through tailwind-merge", () => {
    render(
      <InlineLink href="/x" className="no-underline">
        plain
      </InlineLink>,
    );
    expect(screen.getByRole("link", { name: "plain" })).toHaveClass("no-underline");
  });
});

describe("InlineRouterLink", () => {
  it("renders a router link with the same styling", () => {
    render(
      <MemoryRouter>
        <InlineRouterLink to="/courses">courses</InlineRouterLink>
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: "courses" });
    expect(link).toHaveClass("text-sky-700", "underline", "underline-offset-2");
    expect(link).toHaveAttribute("href", "/courses");
  });
});
