import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { HelpLink } from "./HelpLink";

function renderLink(slug: string) {
  return render(
    <MemoryRouter>
      <HelpLink slug={slug} />
    </MemoryRouter>,
  );
}

describe("HelpLink", () => {
  it("links to the help article with an accessible label", () => {
    renderLink("welcome");
    const link = screen.getByRole("link", { name: "Help: Welcome to CornMark" });
    expect(link).toHaveAttribute("href", "/help/welcome");
    expect(link).toHaveAttribute("title", "Welcome to CornMark");
  });

  it("renders nothing for an unknown slug", () => {
    const { container } = renderLink("no-such-article");
    expect(container).toBeEmptyDOMElement();
  });
});
