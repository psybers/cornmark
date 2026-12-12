import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { NewTabLink } from "./NewTabLink";

describe("NewTabLink", () => {
  it("opens safely in a new tab and discloses that behavior in its accessible name", () => {
    render(<NewTabLink href="/files/report.pdf">report.pdf</NewTabLink>);

    const link = screen.getByRole("link", {
      name: "report.pdf opens in a new tab",
    });
    expect(link).toHaveAttribute("href", "/files/report.pdf");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("keeps the visual indicator out of the accessibility tree", () => {
    render(<NewTabLink href="https://example.com">Example</NewTabLink>);

    const link = screen.getByRole("link", {
      name: "Example opens in a new tab",
    });
    const indicator = link.querySelector('[aria-hidden="true"]');
    expect(indicator).toHaveTextContent("↗");
  });
});
