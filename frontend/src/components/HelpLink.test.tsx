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


  it("deep-links to a labelled topic inside an article", () => {
    render(
      <MemoryRouter>
        <HelpLink
          slug="quizzes-staff"
          hash="grading"
          topic="grading quizzes"
        />
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", {
      name: "Help: grading quizzes in Quizzes for staff",
    });
    expect(link).toHaveAttribute("href", "/help/quizzes-staff#grading");
    expect(link).toHaveAttribute("title", "grading quizzes — Quizzes for staff");
  });

  it("renders nothing for an unknown slug", () => {
    const { container } = renderLink("no-such-article");
    expect(container).toBeEmptyDOMElement();
  });
});
