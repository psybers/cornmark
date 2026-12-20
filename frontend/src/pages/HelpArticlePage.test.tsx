import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HelpArticlePage } from "./HelpArticlePage";

function stubMe(body: unknown, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    ),
  );
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/help/:slug" element={<HelpArticlePage />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "cornmark_help_role=; path=/; max-age=0";
});

describe("HelpArticlePage", () => {
  it("renders an article with its Markdown body", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/welcome");
    expect(
      await screen.findByRole("heading", { name: "Welcome to CornMark" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/grading workspace for courses/),
    ).toBeInTheDocument();
  });

  it("resolves .md cross-links to SPA routes", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/welcome");
    const article = await screen.findByRole("article");
    const link = within(article).getByRole("link", {
      name: "Courses, roles, and joining",
    });
    expect(link).toHaveAttribute("href", "/help/courses-and-roles");
  });

  it("shows related articles from the same category", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/exam-grading-workflow");
    const nav = await screen.findByRole("navigation", {
      name: "Related articles",
    });
    expect(
      within(nav).getByRole("link", { name: "Exam templates and outlines" }),
    ).toHaveAttribute("href", "/help/exam-template-outline?role=instructor");
  });

  it("shows the role variant requested via ?role=", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/exam-grading-workflow?role=ta");
    expect(
      await screen.findByRole("heading", { name: "Grading exams as a TA" }),
    ).toBeInTheDocument();
    expect(document.cookie).toContain("cornmark_help_role=ta");
  });

  it("renders exactly one level-1 heading per article", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/accessibility");
    expect(
      await screen.findByRole("heading", {
        name: "Accessibility and screen readers",
      }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });


  it("scrolls and moves focus to a deep-linked article section", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/quizzes-staff#grading");
    const heading = await screen.findByRole("heading", {
      name: "Grading",
      level: 2,
    });
    expect(heading).toHaveAttribute("id", "grading");
    await waitFor(() => expect(heading).toHaveFocus());
  });

  it("shows a not-found state for unknown slugs", async () => {
    stubMe({ code: "unauthenticated", detail: "no", request_id: "" }, 401);
    renderAt("/help/no-such-article");
    expect(
      await screen.findByRole("heading", { name: "Help article not found" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Browse all help articles" }),
    ).toHaveAttribute("href", "/help");
  });
});
