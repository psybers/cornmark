import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PageHeader, PageState } from "./PageHeader";

describe("PageHeader", () => {
  it("renders the page title as the level-one heading with description and actions", () => {
    render(
      <PageHeader
        title="Roster"
        description="2 active learners"
        actions={<button type="button">Invite</button>}
      />,
    );

    expect(screen.getByRole("heading", { name: "Roster", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("2 active learners")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Invite" })).toBeInTheDocument();
  });

  it("keeps the page heading present around loading and error states", () => {
    render(
      <PageState title="Quizzes">
        <p>Loading quizzes…</p>
      </PageState>,
    );

    expect(screen.getByRole("heading", { name: "Quizzes", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("Loading quizzes…")).toBeInTheDocument();
  });
});
