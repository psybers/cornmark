import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";

import { HelpArticlePage } from "./HelpArticlePage";

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/help/:slug" element={<HelpArticlePage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("HelpArticlePage", () => {
  it("renders an article with its Markdown body", () => {
    renderAt("/help/welcome");
    expect(
      screen.getByRole("heading", { name: "Welcome to CornMark" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/grading workspace for courses/),
    ).toBeInTheDocument();
  });

  it("resolves .md cross-links to SPA routes", () => {
    renderAt("/help/welcome");
    const article = screen.getByRole("article");
    const link = within(article).getByRole("link", {
      name: "Courses, roles, and joining",
    });
    expect(link).toHaveAttribute("href", "/help/courses-and-roles");
  });

  it("shows related articles from the same category", () => {
    renderAt("/help/exam-grading-workflow");
    const nav = screen.getByRole("navigation", { name: "Related articles" });
    expect(nav).toBeInTheDocument();
    expect(
      within(nav).getByRole("link", { name: "Exam templates and outlines" }),
    ).toHaveAttribute("href", "/help/exam-template-outline");
  });

  it("shows a not-found state for unknown slugs", () => {
    renderAt("/help/no-such-article");
    expect(
      screen.getByRole("heading", { name: "Help article not found" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Browse all help articles" }),
    ).toHaveAttribute("href", "/help");
  });
});
